# 版本归档说明

根目录的 [`README.md`](../../README.md) 永远对应**当前最新版本**（GitHub 首页展示用）。

为了让每个发布视频 / 旧文章 / 旧链接都能找到当时的说明与截图，从 v1.0.0 起采用以下约定：

```
docs/versions/
└── vX.Y.Z/                # 一个已发布版本一个文件夹（与 git tag 同名）
    ├── README.md          # 该版本 README 的快照（图片链接改为同目录）
    ├── *.png              # 该版本 README 用到的截图
    └── ...
```

- **版本号**：语义化版本 `MAJOR.MINOR.PATCH`，写在根目录 `VERSION` 和 `board.html` 的 `APP_VERSION` 里，并在 Git 打同名 tag（`vX.Y.Z`）。
- **数据格式版本**（`data/tasks.json` 里的 `version`）与程序版本分开记；只有数据结构不兼容时才升级数据版本，并在 `serve.py` 里提供自动迁移。
- **每次发新版时的顺序**：
  1. 把当前根目录 `README.md` 和截图复制到 `docs/versions/<旧版本号>/`（README 里的图片路径改成本目录相对路径，顶部加归档说明）；
  2. 更新 `README.md`、`docs/` 截图、`CHANGELOG.md`、`VERSION` 与 `board.html` 的 `APP_VERSION`；
  3. 提交后打 tag：`git tag -a vX.Y.Z -m "vX.Y.Z · 简介"`。
- 旧版本代码本身由 git tag 保存，例如复现 v1.0.0：`git checkout v1.0.0`。
