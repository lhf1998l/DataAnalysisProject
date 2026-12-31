# 轻量应用服务器部署说明

适用环境:

- 服务器镜像: `Ubuntu 22.04`
- 容器环境: `Docker 26`
- 项目结构: `MySQL 8 + Spring Boot + Nginx`

## 1. 项目当前部署方式

仓库根目录已经提供了这些文件:

- `docker-compose.yml`
- `deploy/init.sql`
- `lottery-backend/Dockerfile`
- `lottery-frontend/Dockerfile`
- `lottery-frontend/nginx.conf`
- `analyzer-service/Dockerfile`（分析接口服务，纯接口无页面：单期Top5 / 6期追号策略 / 批量追号统计）

这套配置的职责是:

- `mysql`: 启动 MySQL 8，并在首次启动时执行 `deploy/init.sql`
- `backend`: 构建并启动 Spring Boot 后端
- `nginx`: 构建前端静态站点，并代理 `/api/` 到后端容器

对外只暴露:

- `80` 端口: 前端页面和后端接口统一从这里访问

## 2. 首次上服务器

建议把项目放到固定目录，例如:

```bash
mkdir -p /opt/lottery
cd /opt/lottery
```

然后把本地项目上传到服务器。常见方式:

```bash
scp -r ./Project2 root@你的服务器IP:/opt/lottery/
```

如果你用 git 管理代码，也可以直接在服务器拉取:

```bash
cd /opt
git clone <你的仓库地址> lottery
cd /opt/lottery
```

## 3. 检查服务器环境

在服务器执行:

```bash
docker --version
docker compose version
```

如果 `docker compose` 不可用，再补装 compose 插件。

## 4. 开放端口

至少放行:

- `80/tcp`

如果你后续要接 HTTPS，再放行:

- `443/tcp`

如果服务器启用了 `ufw`:

```bash
ufw allow 80/tcp
ufw allow 443/tcp
ufw reload
```

同时确认云服务器控制台的安全组也放通了 `80/443`。

## 5. 启动项目

进入项目根目录:

```bash
cd /opt/lottery
```

前端静态资源已改为**宿主机预构建**：`lottery-frontend/Dockerfile` 只做 `nginx:1.27-alpine` + `COPY dist /usr/share/nginx/html`，
不再在容器内执行 `npm ci` / `npm run build`（避免每次部署因 npm 源慢卡十几分钟）。因此更新前端时先在
`lottery-frontend/` 目录执行 `npm ci && npm run build` 生成 `dist/`，再执行下面的命令；`dist/` 被 `.gitignore` 忽略，
需随部署一并传到服务器对应目录。

直接启动:

```bash
docker compose up -d --build
```

查看状态:

```bash
docker compose ps
```

查看日志:

```bash
docker compose logs -f
```

单独看某个服务:

```bash
docker compose logs -f mysql
docker compose logs -f backend
docker compose logs -f nginx
```

## 6. 访问方式

启动成功后，浏览器直接访问:

```text
http://你的服务器IP/
```

接口和文档路径:

- 前端: `/`
- Swagger: `/swagger-ui.html`
- OpenAPI: `/v3/api-docs`

例如:

```text
http://你的服务器IP/swagger-ui.html
```

## 7. 数据库初始化说明

`docker-compose.yml` 里已经挂载了:

- `./data/mysql:/var/lib/mysql`
- `./deploy/init.sql:/docker-entrypoint-initdb.d/init.sql:ro`

含义:

- 第一次启动时，MySQL 会执行 `deploy/init.sql`
- 数据会持久化到宿主机的 `data/mysql`

注意:

- `docker-entrypoint-initdb.d` 只会在数据库目录为空时执行
- 如果你改了 `deploy/init.sql`，但已经有旧数据，重启容器不会再次执行

如果你要重新初始化整库:

```bash
docker compose down
rm -rf data/mysql
docker compose up -d --build
```

这会清空数据库数据，只能在确认可以删库时使用。

## 8. 当前默认账号信息

当前仓库里的数据库配置是:

- 数据库名: `lottery_db`
- 用户名: `root`
- 密码: `123456`

对应文件:

- `docker-compose.yml`
- `lottery-backend/src/main/resources/application.yml`

虽然 compose 已通过环境变量覆盖后端数据库地址，但密码仍然是默认值。上线前至少把下面两处一起改掉:

- `docker-compose.yml` 中的 `MYSQL_ROOT_PASSWORD`
- `docker-compose.yml` 中的 `SPRING_DATASOURCE_PASSWORD`

如果要改数据库名或账号，也要同步调整:

- `MYSQL_DATABASE`
- `SPRING_DATASOURCE_URL`
- `SPRING_DATASOURCE_USERNAME`

## 9. 域名和 HTTPS

如果你只是先验证功能，直接用 `http://服务器IP/` 就够了。

如果你要正式对外使用，建议:

1. 域名解析到服务器公网 IP
2. 使用 Nginx 或网关接入 HTTPS
3. 申请证书，例如 Let's Encrypt

当前项目内部已经有一个容器内 Nginx，最简单的正式方案有两种:

1. 直接修改当前 `lottery-frontend/nginx.conf`，让容器内 Nginx 监听 `443`
2. 保持当前项目不变，在宿主机或外层再放一个反向代理做 HTTPS 终止

如果你只是轻量服务器单项目部署，第二种更稳，后续续签证书也更清晰。

## 10. 后续更新流程

代码更新后，在服务器项目目录执行:

```bash
cd /opt/lottery
docker compose up -d --build
```

如果你确认某个旧镜像需要清理:

```bash
docker image prune -f
```

## 11. 常见问题

### 11.1 页面能打开但接口报错

先看后端日志:

```bash
docker compose logs -f backend
```

重点检查:

- MySQL 是否启动成功
- 后端是否成功连接 `mysql:3306`
- 表是否初始化完成

### 11.2 MySQL 初始化脚本没执行

通常是因为 `data/mysql` 已经存在旧数据。删除数据目录后重建才会重新执行初始化脚本。

### 11.3 上传文件失败

当前 Nginx 已配置:

```nginx
client_max_body_size 50m;
```

后端也配置了:

- `max-file-size: 50MB`
- `max-request-size: 50MB`

如果后续文件超过 50MB，需要同时改前端 Nginx 和后端 Spring 配置。

## 12. 推荐的实际上线命令

如果你现在就要在服务器部署，按这个顺序执行即可:

```bash
cd /opt/lottery
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 mysql
docker compose logs --tail=100 backend
docker compose logs --tail=100 nginx
```

然后访问:

```text
http://你的服务器IP/
```

## 13. 分析服务（analyzer）

`analyzer-service/` 是一个独立的 Python 服务，**只提供接口、不含任何页面**——所有界面统一在主应用
（`lottery-frontend`）里，对应「单期Top5」「6期追号策略」「批量追号统计」「已落库记录」「实际失败记录」「按日期抓取入库」「按月重建数据」等页面。

接口清单:

- `POST /api/analyze`: 单期 Top5 分析
- `POST /api/strategy`: 6期追号策略
- `POST /api/batch/run` / `POST /api/batch/save`、`GET /api/batch/status|result|saved`: 批量追号统计
- `GET /api/failure/list`、`POST /api/failure/create|update|delete`: 实际失败记录（手动录入的 CRUD）
- `GET /api/daily/preview?date=YYYY-MM-DD&scope=full|standard`: 按日期预览拉取条数与首尾期号
- `GET /api/daily/export?date=YYYY-MM-DD&scope=full|standard`: 按日期拉取并下载 Excel 2003 XML（`.xls`）
- `POST /api/monthly/run`、`GET /api/monthly/status?job_id=`: 按月逐日重建任务（后台线程，按 job_id 查进度）
- `GET /health`: 健康检查，返回服务信息与接口清单（`GET /` 同义）

按日期抓取入库（主应用侧边栏第 10 项）：

- 数据源为 `m.366829.com:8760` 大发PK10 开奖历史接口（`daily_fetch.py`，通过 `curl` 子进程调用，
  镜像内已安装 `curl`），响应为 base64(gzip(JSON))，纯 HTTP、不依赖无头浏览器。
- `scope=full` 拉取全天 1440 期；`scope=standard` 仅保留序号 040~1319（1280 期，与历史库口径一致）。
  期号格式：序号 <1000 输出 11 位，>=1000 输出 12 位。
- 生成的 XLS 三列 `ID / 期号 / 开奖号`，与 `/api/lottery/import` 模板一致；前端「下载并导入数据库」
  直接把该文件 multipart 提交到现有导入接口。可用 `DAILY_SOURCE_BASE` / `DAILY_GAME_ID` / `DAILY_CURL_BIN`
  环境变量覆盖数据源。

按月重建数据（主应用侧边栏第 11 项，组件 `MonthlyRebuild.vue`）：

- 选择月份（不允许未来月份）、口径（`standard` 1280 期/天 或 `full` 1440 期/天）与写入目标
  `mode`：`both`（两张表都写）、`records`（只写 `lottery_record`）、`analysis`（只写 `dynamic_analysis_record`）。
- 提交到 `POST /api/monthly/run` 后由 analyzer 后台线程逐日执行（每 2 秒轮询 `GET /api/monthly/status`），
  关闭页面不中断；同时只允许一个任务运行，保留最近 20 个任务。
- `records` / `both` 复用 `daily_fetch` 拉数并调用 `POST /api/lottery/import`；
  `analysis` / `both` 调用 `POST /api/lottery/dynamic-rules/save-all` 重算当天 1~10 名变动规则分析。
- Docker 部署默认走容器网络 `http://backend:8080`，宿主机运行可用 `MONTHLY_IMPORT_URL` /
  `MONTHLY_SAVE_ALL_URL`（或 `REBUILD_IMPORT_URL` / `REBUILD_SAVE_ALL_URL`）覆盖。

`analyzer-service/rebuild_2026.py`（批量重建 2026 全年数据）：

- 逐日调用 `daily_fetch` 拉数 → `POST /api/lottery/import` 导入底表 → `POST /api/lottery/dynamic-rules/save-all`
  重算当天 1~10 名的变动规则分析；默认 `--scope standard`（040~1319，1280 行/天，与历史库口径一致），
  `--scope full` 可拉全天 1440 期。
- 支持断点续跑（`rebuild_2026.done`）、失败重试与失败清单（`rebuild_2026.failed`）、`--dry-run` 只拉数不入库。
- 服务器后台执行：`nohup python3 rebuild_2026.py > rebuild_2026.log 2>&1 &`；
  接口地址可用 `REBUILD_IMPORT_URL` / `REBUILD_SAVE_ALL_URL` 覆盖（默认走 nginx 的 `http://127.0.0.1`）。

批量追号统计的落库行为：

- `POST /api/batch/run` 默认 `auto_save=true`，统计跑完自动写入 `chase_batch_result`，
  前端不再提供「写入数据库」按钮；需要只算不写时传 `auto_save=false`。
- 落库只覆盖「同 日期 + 同口径（lookback_mode / top_k / chase_count）+ 本次序号区间」的行，
  分区间多次统计不会互相删除，同参数重跑幂等。
- `GET /api/batch/saved` 支持条件查询：`date` 或 `date_start`+`date_end`、`issue_no`（前缀）、
  `issue_suffix`（后缀）、`seq_start`+`seq_end`、`position`、`result`、`is_recommended`，
  配合 `page`+`size` 分页；返回 `total` / `pages` / `summary`（全中、全不中、
  推荐名次及其全中·全不中、涉及日期数）/ `rows`。

实际失败记录（`actual_failure_record` 表，字段全部手工录入）：

- 四个业务字段：`record_date`（日期，yyyyMMdd）、`issue_no`（期号，8~16 位数字）、
  `recommended_rule`（推荐规则）、`actual_rule`（实际下注规则），均必填，规则字段最长 500 字符。
- 表在首次调用任一 failure 接口时自动创建（`CREATE TABLE IF NOT EXISTS`）。
- `GET /api/failure/list` 支持 `keyword`（模糊匹配期号/推荐规则/实际下注规则）、
  `date_from`+`date_to`（日期区间）、`page`+`size` 分页，按日期倒序返回。
- `POST /api/failure/delete` 接受 `{"ids": [1, 2]}` 批量删除；非法参数返回 400 + 中文原因。

Docker 部署时它作为 `analyzer` 服务随 `docker compose up -d --build` 一起启动，
Nginx 已把 `/analyzer/` 反代到该服务，前端各页面无需额外配置。

数据库连接通过环境变量注入（默认值见 `analyzer-service/app.py`）:

- `LOTTERY_DB_HOST`: compose 中默认指向容器网络内的 `mysql`，也可改为外部库地址
- `LOTTERY_DB_PORT` / `LOTTERY_DB_USER` / `LOTTERY_DB_PASSWORD` / `LOTTERY_DB_NAME`

本地开发时单独启动:

```bash
cd analyzer-service
python app.py   # 需要 pymysql: pip install pymysql
```

服务默认监听 `127.0.0.1:8765`，Vite 开发服务器已配置 `/analyzer` 代理。
