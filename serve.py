# -*- coding: utf-8 -*-
"""Project Board 本地启动器与轻量后端：
1. 提供静态文件服务（board.html 等）。
2. 提供 /api/data、/api/config、/api/ai/generate、/api/reset 本地 REST 接口。
3. 接管 data/tasks.json 的读写、V1 -> V2 无损自动迁移与 data/bak/ 快照备份。
4. 首次启动或 data/tasks.json 被删时，自动从 data.blank.json 生成空白数据。
"""
import copy
import datetime
import http.server
import json
import os
import shutil
import socket
import socketserver
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
TASKS_FILE = os.path.join(DATA_DIR, "tasks.json")
BLANK_FILE = os.path.join(BASE_DIR, "data.blank.json")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
BAK_DIR = os.path.join(DATA_DIR, "bak")

os.chdir(BASE_DIR)

DATA_LOCK = threading.Lock()

DEFAULT_CONFIG = {
    "dailyAvailableMinutes": 120,
    "apiBaseUrl": "https://api.openai.com/v1",
    "apiKey": "",
    "modelName": "gpt-4o-mini",
}


def now_date_str():
    return datetime.date.today().strftime("%Y-%m-%d")


def now_ts_str():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")


def atomic_write_json(path, payload):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def read_json_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def create_backup(force=False, tag=None):
    """创建 data/bak/ 快照。
    - 每日首次写入创建 tasks_YYYY-MM-DD.json。
    - 当 force=True 时，额外创建一个带时间戳的强制快照。
    """
    if not os.path.isfile(TASKS_FILE):
        return None
    os.makedirs(BAK_DIR, exist_ok=True)
    date_str = now_date_str()
    daily_name = f"tasks_{date_str}.json"
    daily_path = os.path.join(BAK_DIR, daily_name)
    created = None

    if not os.path.isfile(daily_path) or os.path.getsize(daily_path) == 0:
        shutil.copy2(TASKS_FILE, daily_path)
        created = daily_name

    if force:
        ts = now_ts_str()
        prefix = f"tasks_{tag}_" if tag else "tasks_force_"
        force_name = f"{prefix}{ts}.json"
        force_path = os.path.join(BAK_DIR, force_name)
        idx = 1
        while os.path.exists(force_path):
            force_name = f"{prefix}{ts}_{idx}.json"
            force_path = os.path.join(BAK_DIR, force_name)
            idx += 1
        shutil.copy2(TASKS_FILE, force_path)
        created = force_name

    return created


def migrate_v1_to_v2(raw_data):
    """幂等将 V1 tasks.json 升级为 V2 结构，确保现有任务、history、sprints、pipeline 零丢失。"""
    data = copy.deepcopy(raw_data)

    data["version"] = 2

    meta = data.setdefault("meta", {})
    if meta.get("dailyAvailableMinutes") is None:
        meta["dailyAvailableMinutes"] = 120
    seq = meta.setdefault("seq", {})
    seq.setdefault("G", 0)

    # 清理 reviews 中 start == null && end == null 的非周期提示语
    reviews = data.get("reviews")
    if isinstance(reviews, list):
        cleaned_reviews = []
        for item in reviews:
            if (
                isinstance(item, dict)
                and item.get("start") is None
                and item.get("end") is None
                and isinstance(item.get("week"), str)
                and item.get("week").strip()
            ):
                if not meta.get("finalReviewPrompt"):
                    meta["finalReviewPrompt"] = item["week"].strip()
                continue
            cleaned_reviews.append(item)
        data["reviews"] = cleaned_reviews

    # 补全 tracks 生命周期字段
    tracks = data.setdefault("tracks", [])
    for tr in tracks:
        if not isinstance(tr, dict):
            continue
        if not tr.get("status"):
            tr["status"] = "active"
        if "archivedAt" not in tr:
            tr["archivedAt"] = None
        if "archiveReason" not in tr or tr["archiveReason"] is None:
            tr["archiveReason"] = ""

    # 根层级新增 goals 数组
    if "goals" not in data or not isinstance(data["goals"], list):
        data["goals"] = []

    # 任务字段增强
    tasks = data.setdefault("tasks", [])
    for t in tasks:
        if not isinstance(t, dict):
            continue
        if "goalId" not in t:
            t["goalId"] = None
        if "acceptance" not in t or t["acceptance"] is None:
            t["acceptance"] = ""
        if "steps" not in t or not isinstance(t.get("steps"), list):
            t["steps"] = []
        if "estMinutes" not in t or t["estMinutes"] is None:
            t["estMinutes"] = 60
        if "dropReason" not in t or t["dropReason"] is None:
            t["dropReason"] = ""

    return data


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(CONFIG_FILE):
        try:
            saved = read_json_file(CONFIG_FILE)
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
        except Exception:
            pass
    return cfg


def save_config(patch):
    cfg = load_config()
    if isinstance(patch, dict):
        if "dailyAvailableMinutes" in patch:
            try:
                mins = int(patch["dailyAvailableMinutes"])
                if mins > 0:
                    cfg["dailyAvailableMinutes"] = mins
            except (TypeError, ValueError):
                pass
        for key in ("apiBaseUrl", "apiKey", "modelName"):
            if key in patch and patch[key] is not None:
                cfg[key] = str(patch[key]).strip()
    atomic_write_json(CONFIG_FILE, cfg)
    return cfg


def read_blank_payload():
    if not os.path.isfile(BLANK_FILE):
        raise FileNotFoundError("data.blank.json 不存在，无法生成空白数据")
    with open(BLANK_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def ensure_tasks_file():
    """data/tasks.json 缺失时（首次运行或刚 clone）从空白模板生成。"""
    if os.path.isfile(TASKS_FILE):
        return
    payload = read_blank_payload()
    payload["updatedAt"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    atomic_write_json(TASKS_FILE, payload)


def reset_tasks_file():
    """先把当前数据强制备份到 data/bak/，再用空白模板覆盖 data/tasks.json。"""
    backup_name = None
    if os.path.isfile(TASKS_FILE):
        backup_name = create_backup(force=True, tag="pre_reset")
    payload = read_blank_payload()
    payload["updatedAt"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    atomic_write_json(TASKS_FILE, payload)
    return backup_name, payload


def load_tasks_v2():
    """读取 tasks.json；缺失时从空白模板生成，version 1 则先备份再无损迁移并落盘。"""
    ensure_tasks_file()
    raw = read_json_file(TASKS_FILE)
    if raw.get("version", 1) < 2:
        create_backup(force=True, tag="v1_pre_migrate")
        migrated = migrate_v1_to_v2(raw)
        atomic_write_json(TASKS_FILE, migrated)
        return migrated
    return raw


class BoardHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        # 避免开发期静态页面被浏览器缓存
        req_path = urllib.parse.urlparse(self.path).path
        if req_path in ("/", "/board.html") or req_path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/data":
            try:
                with DATA_LOCK:
                    data = load_tasks_v2()
                self.send_json(200, data)
            except FileNotFoundError as e:
                self.send_json(404, {"error": str(e)})
            except Exception as e:
                self.send_json(500, {"error": f"读取数据失败: {e}"})
            return

        if path == "/api/config":
            try:
                with DATA_LOCK:
                    cfg = load_config()
                self.send_json(200, cfg)
            except Exception as e:
                self.send_json(500, {"error": f"读取配置失败: {e}"})
            return

        if path == "/":
            self.path = "/board.html"

        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            body = self.read_json_body()
        except Exception as e:
            self.send_json(400, {"error": f"无效的 JSON 请求体: {e}"})
            return

        if path == "/api/reset":
            try:
                with DATA_LOCK:
                    backup_name, payload = reset_tasks_file()
                self.send_json(200, {"ok": True, "backup": backup_name, "data": payload})
            except FileNotFoundError as e:
                self.send_json(404, {"error": str(e)})
            except Exception as e:
                self.send_json(500, {"error": f"清空数据失败: {e}"})
            return

        if path == "/api/data":
            if not isinstance(body, dict):
                self.send_json(400, {"error": "请求体必须为 JSON 对象"})
                return

            force_backup = str(query.get("forceBackup", ["false"])[0]).lower() in ("1", "true", "yes")
            if isinstance(body.get("forceBackup"), bool):
                force_backup = force_backup or body["forceBackup"]

            if isinstance(body.get("data"), dict) and "tasks" in body["data"]:
                payload = dict(body["data"])
            else:
                payload = dict(body)
                payload.pop("forceBackup", None)

            if not isinstance(payload.get("tasks"), list) or not isinstance(payload.get("tracks"), list):
                self.send_json(400, {"error": "数据缺少有效的 tasks 或 tracks 数组，已拒绝写入"})
                return

            if payload.get("version", 1) < 2:
                payload = migrate_v1_to_v2(payload)

            try:
                with DATA_LOCK:
                    backup_name = create_backup(force=force_backup)
                    atomic_write_json(TASKS_FILE, payload)
                self.send_json(200, {
                    "ok": True,
                    "backup": backup_name,
                    "version": payload.get("version", 2),
                    "updatedAt": payload.get("updatedAt"),
                })
            except Exception as e:
                self.send_json(500, {"error": f"写入数据失败: {e}"})
            return

        if path == "/api/config":
            try:
                with DATA_LOCK:
                    cfg = save_config(body)
                self.send_json(200, {"ok": True, "config": cfg})
            except Exception as e:
                self.send_json(500, {"error": f"保存配置失败: {e}"})
            return

        if path == "/api/ai/generate":
            self.handle_ai_generate(body)
            return

        self.send_json(404, {"error": f"未知接口: {path}"})

    def handle_ai_generate(self, body):
        with DATA_LOCK:
            cfg = load_config()

        api_key = (cfg.get("apiKey") or "").strip()
        if not api_key:
            self.send_json(400, {"error": "尚未在 data/config.json 中配置 apiKey"})
            return

        base_url = (cfg.get("apiBaseUrl") or DEFAULT_CONFIG["apiBaseUrl"]).strip().rstrip("/")
        if base_url.endswith("/chat/completions"):
            endpoint = base_url
        else:
            endpoint = base_url + "/chat/completions"

        model_name = (body.get("model") or cfg.get("modelName") or DEFAULT_CONFIG["modelName"]).strip()
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            messages = []
            if body.get("system"):
                messages.append({"role": "system", "content": str(body["system"])})
            if body.get("prompt"):
                messages.append({"role": "user", "content": str(body["prompt"])})

        if not messages:
            self.send_json(400, {"error": "请求缺少 messages 或 prompt"})
            return

        req_payload = {
            "model": model_name,
            "messages": messages,
            "temperature": body.get("temperature", 0.3),
        }
        if body.get("response_format"):
            req_payload["response_format"] = body["response_format"]

        req_data = json.dumps(req_payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=req_data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                resp_text = resp.read().decode("utf-8")
                upstream = json.loads(resp_text)
                content = ""
                choices = upstream.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    msg = choices[0].get("message") or {}
                    content = msg.get("content") or ""
                self.send_json(200, {
                    "ok": True,
                    "content": content,
                    "raw": upstream,
                })
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            self.send_json(e.code or 502, {
                "error": f"上游模型接口返回 HTTP {e.code}",
                "detail": err_body,
            })
        except urllib.error.URLError as e:
            self.send_json(502, {"error": f"请求模型接口失败: {e.reason}"})
        except Exception as e:
            self.send_json(500, {"error": f"AI 代理调用异常: {e}"})


class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def free_port(start=8777):
    p = start
    while p < start + 40:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                p += 1
    return start


def find_chromium():
    """优先用 Chrome / Edge。"""
    cands = [
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def open_browser(url):
    exe = find_chromium()
    if exe:
        try:
            subprocess.Popen([exe, url])
            return
        except Exception:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main():
    port = int(os.environ.get("PORT", "0") or "0") or free_port()
    url = "http://127.0.0.1:%d/board.html" % port

    try:
        ensure_tasks_file()
    except Exception as e:
        print("  [提示] %s" % e)

    print("=" * 50)
    print("  Project Board")
    print("  " + url)
    print()
    print("  这个窗口不要关，关掉看板就停了。")
    print("  用完后直接关窗口即可。")
    print("=" * 50)

    if os.environ.get("NO_BROWSER") != "1":
        open_browser(url)

    try:
        with ThreadingTCPServer(("127.0.0.1", port), BoardHandler) as httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    except OSError as e:
        print("\n启动失败：%s" % e)
        print("可能端口被占用，或者被安全软件拦了。")
        input("按回车退出...")


if __name__ == "__main__":
    main()
