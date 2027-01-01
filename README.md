# 喂养本

给一家人用的「产前待办清单 + 产后宝宝记录」手机网页 PWA。自托管在本机 Docker，
数据（SQLite + 备份 + 预留的照片目录）全部放在宿主机 `./data`。

> 注：文档中的 `feeding.example.com` 是脱敏示例域名，部署时请换成你自己的域名。

- 对外入口：<https://feeding.example.com>（本机 Cloudflare Tunnel → `http://127.0.0.1:8898`）
- 设计与需求：[`md/REQUIREMENTS.md`](md/REQUIREMENTS.md)、[`design/`](design/)
- 当前进度：**M1 已上线**（共享口令登录、记录人、三份种子清单 / 条目勾选、PWA、每日备份、导出）；**M2 记录与健康已上线（2026-12-26）**：记录页、健康页（生长测量 + 折线、体温记录、国家免疫规划 22 剂疫苗与自选疫苗、用药/补剂记录与定时提醒）；**2027-01-01 尿布记录改版 + 纸尿裤资产库已上线**：记录由「排泄」改为「尿布」（换下时间、湿 / 脏 / 混合、按状态切换尿色 / 便色、性状、内容物、是否使用尿布、漏尿 / 漏便事件、备注；旧 `diaper_logs` 已按拍板清空重建），选「使用了」自动扣纸尿裤 1 片；统计 tab 上线纸尿裤库存（余片 / 日均 / 剩余天数 / 成本 / 入库 / 校准 / 设置 / 流水 / 首页提醒条）；**2027-01-01 第二轮资产库多商品改版已上线**：奶粉（品牌 / 型号多款独立库存，按勺扣减、开罐与临期、成本、剩余天数）与纸尿裤都支持多款；统计页「资产设置」放转奶阶段开关 + 默认扣减奶粉 + 默认扣减纸尿裤；喂奶记录在转奶阶段可选款扣减、平时扣默认款；尿布记录选「使用了」可选纸尿裤（默认预选默认款）；首页提醒条按在用商品逐条提醒。

## 首次使用

1. 手机打开 <https://feeding.example.com> → 自动跳到「设置家庭口令」→ 设置一个全家人共用的口令（至少 4 位，只存哈希）。
2. 进入后用「导入种子清单」生成三份清单：待产物资清单（25 项，按 产房 / 待产包 / 孕妈 / 小宝宝 / 家里 分组）、产后爸爸必做（11 项）、自定义；条目支持 分组、品牌型号、数量、单位、单价（小计 = 单价 × 数量）、备注，页面显示整份清单与各分组的金额小计；清单进度条右侧的垃圾桶按钮可删除整份清单（连同条目，弹窗二次确认；删空后可重新导入种子）；每个条目行右侧的垃圾桶按钮可删除单个条目（同样弹窗确认，编辑条目弹层底部的「删除这个条目」也走同一确认弹窗）。
3. 点右上角记录人可切换爸爸 / 妈妈 / 奶奶 / 爷爷（可在弹层里增删，手机会记住上次选择）；需要打字的新增/编辑（新建清单、添加/编辑条目、添加记录人、修改口令）都用居中弹窗，会随输入法弹出自动上移，不会被键盘挡住。
4. 手机浏览器菜单 →「添加到主屏幕」，之后从桌面图标进入，显示为全屏应用。

## 部署与运维

```bash
docker compose -f docker/docker-compose.yml up -d --build      # 构建并启动（host 网络，gunicorn 只听 127.0.0.1:8898）
docker compose -f docker/docker-compose.yml logs -f --tail=50  # 查看日志
docker compose -f docker/docker-compose.yml restart            # 重启
```

- 端口只绑定本机回环 `127.0.0.1:8898`，外网只能经 Cloudflare Tunnel 进入；隧道侧已添加 `feeding.example.com → http://localhost:8898`。
- 会话 cookie 为 `HttpOnly` + `SameSite=Lax` + `Secure`（经 HTTPS 隧道访问）；本地 HTTP 调试可临时设 `FEEDING_COOKIE_SECURE=0`。
- 会话密钥首次启动自动生成在 `data/secret_key`（0600，不进仓库）。

### 数据、备份与导出

- 数据库：`data/feeding.db`（SQLite WAL）。要手动备份可停容器后复制该文件及 `-wal/-shm`，或：
  ```bash
  docker exec feeding-book flask --app "app:create_app()" backup-now
  ```
- 自动备份：容器内后台线程每天 03:00（上海时间）后做一次在线快照到 `data/backups/feeding-YYYYMMDD-HHMMSS.sqlite3`，保留 14 天。
- 页面导出：设置 → 导出 CSV / 导出 JSON（不含口令哈希等敏感配置）。
- 照片：`data/uploads/` 已预留并在数据库建好 `attachments` 表，第二批再做上传界面。

### 修改前端后再发布

静态资源没有构建链，直接改 `app/static/app.css` / `app/static/app.js` / `app/templates/` 后重新构建容器：

```bash
docker compose -f docker/docker-compose.yml up -d --build
```

Service Worker 对静态资源采用「网络优先、失败回退缓存」，更新后重新打开即生效。

## 项目结构

```
app/
  __init__.py        应用工厂：配置、登录拦截、安全响应头、模板上下文
  auth.py            首次设置口令 / 登录 / 退出
  main.py            页面路由框架、清单与条目、记录人、导出、PWA 资源
  records.py         M2 记录与健康：喂奶 / 睡眠 / 尿布 / 生长 / 体温 / 疫苗 / 用药 / 提醒 / 撤销 + 资产库（奶粉 / 纸尿裤多商品、默认扣减、转奶阶段、入库 / 校准 / 剩余天数 / 成本）
  helpers.py         上海时区时间格式化、settings 读写、CSRF、安全跳转
  db.py              SQLite 连接（WAL）与初始化
  backup.py          每日自动备份与 backup-now 命令
  schema.sql         完整表结构（含 M2 记录 / 疫苗 / 用药 / 纸尿裤资产表）
  seed.py            三份种子清单内容
  templates/         base / login / lists / record / health / stats / _med_dialog
  static/            app.css、app.js、sw.js、icons/
tests/test_m1.py     M1 回归测试（pytest）
tests/test_list_groups.py  清单分组 / 类型 / 金额测试
tests/test_m2.py     M2 回归测试（记录 / 健康 / 提醒 / 撤销 / 导出）
docker/
  Dockerfile
  docker-compose.yml
  Dockerfile.dockerignore
md/
  REQUIREMENTS.md   需求文档与决策记录
```

## 本地测试

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q tests/
```

本地 HTTP 跑开发实例（不影响生产 `data/`）：

```bash
FEEDING_DATA_DIR=/tmp/feeding-dev FEEDING_COOKIE_SECURE=0 FEEDING_DISABLE_BACKUP=1 \
  .venv/bin/gunicorn --bind 127.0.0.1:8901 "app:create_app()"
```
