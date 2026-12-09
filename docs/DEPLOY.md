# 部署说明

星星打卡是一个网站，部署到一台 Linux 服务器（VPS）上后，家长和孩子用手机、平板、电脑的浏览器访问。

- 后端只用 Python 标准库 + SQLite，没有第三方依赖，一个容器就能跑，内存占用约 30 MB。
- 所有数据在一个 SQLite 文件里（`checkin.db`）。

下面按情况选一种方式：

| 你的情况 | 看哪一节 |
|---|---|
| 一台全新的 VPS，只想跑这个 | [一、Docker + 自带 Caddy（最简单）](#一docker--自带-caddy最简单) |
| VPS 上已经有 Nginx 跑着别的网站 | [二、Docker + 已有的 Nginx](#二docker--已有的-nginx) |
| 不想装 Docker | [三、不用 Docker（systemd）](#三不用-dockersystemd) |
| 先在自己电脑上试试 | [本地试用](#本地试用) |

---

## 准备

1. **一台 VPS**：Ubuntu / Debian 等任意 Linux，1 核 512 MB 内存就够。
2. **一个域名**，加一条 DNS 记录指向 VPS：
   - 类型 `A`，名称如 `checkin`（得到 `checkin.你的域名`），内容是 VPS 的公网 IP。
   - 如果用 Cloudflare，可以开代理（橙色云朵），见[使用 Cloudflare](#使用-cloudflare)。
3. **获取代码**：
   ```bash
   git clone https://github.com/<你的用户名>/kids-checkin.git
   cd kids-checkin
   ```
4. 方式一、二需要装 Docker（含 Compose 插件）：
   ```bash
   curl -fsSL https://get.docker.com | sh
   ```

> ⚠️ **部署完成后请马上打开网址设置家长密码。** 在设置之前，任何打开这个网址的人都能完成首次设置。

---

## 一、Docker + 自带 Caddy（最简单）

适合 80 / 443 端口没被占用的服务器。Caddy 会自动申请和续期 HTTPS 证书。

```bash
cp .env.example .env
nano .env                       # 把 DOMAIN 改成你的域名，例如 checkin.example.com
docker compose --profile caddy up -d --build
```

等几十秒，打开 `https://你的域名`。

- 防火墙需要放行 80 和 443：`sudo ufw allow 80,443/tcp`
- 证书申请失败时看日志：`docker compose logs caddy`。常见原因是 DNS 还没生效，或者 80 端口不通。

---

## 二、Docker + 已有的 Nginx

服务器上已经有 Nginx 占着 80 / 443 时，只启动 app 容器，由 Nginx 转发。

**1. 启动 app**，选一个没被占用的本机端口（例如 8092）：

```bash
echo "APP_PORT=8092" > .env
docker compose up -d --build        # 不带 --profile caddy
curl http://127.0.0.1:8092/api/health   # 应返回 {"ok": true}
```

容器只监听 `127.0.0.1`，外网不能直接访问，只能经过 Nginx。

**2. 加 Nginx 站点**：

```bash
sudo cp deploy/nginx.conf.example /etc/nginx/conf.d/checkin.conf
sudo nano /etc/nginx/conf.d/checkin.conf    # 改域名、证书路径、端口
sudo nginx -t && sudo systemctl reload nginx
```

**3. 证书**，二选一：

- Let's Encrypt：`sudo apt install certbot python3-certbot-nginx && sudo certbot --nginx -d checkin.example.com`
- Cloudflare 源站证书：见下面的[使用 Cloudflare](#使用-cloudflare)。

> 提示：Nginx 1.25 以下不支持 `http2 on;`，示例里没有写。需要 HTTP/2 时，老版本请写 `listen 443 ssl http2;`。

---

## 三、不用 Docker（systemd）

需要 Python 3.10+（Ubuntu 22.04 / Debian 12 自带的就可以）。

```bash
sudo useradd --system --no-create-home checkin
sudo git clone https://github.com/<你的用户名>/kids-checkin.git /opt/kids-checkin
sudo mkdir -p /opt/kids-checkin/data && sudo chown checkin /opt/kids-checkin/data
sudo cp /opt/kids-checkin/deploy/kids-checkin.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now kids-checkin
curl http://127.0.0.1:8080/api/health
```

然后参考[第二种方式](#二docker--已有的-nginx)第 2、3 步配置 Nginx，把端口改成 8080。也可以用 Caddy，一行就够：`checkin.example.com { reverse_proxy 127.0.0.1:8080 }`。

---

## 使用 Cloudflare

域名托管在 Cloudflare、并开了代理（橙色云朵）时：

1. **SSL/TLS 模式**选 `Full (strict)`。
2. **源站证书**：Cloudflare 后台 → SSL/TLS → Origin Server → Create Certificate，可以签一张 `*.你的域名` 的通配符证书，有效期 15 年。把证书和私钥保存到服务器上，在 Nginx 配置里的 `ssl_certificate` / `ssl_certificate_key` 填这两个文件的路径。
3. **真实 IP**：把 Nginx 配置里的 `X-Forwarded-For $remote_addr` 改成 `X-Forwarded-For $http_cf_connecting_ip`，否则登录失败限速会把所有人当成同一个 IP（Cloudflare 的）。
4. 可选：再套一层 Cloudflare Access（Zero Trust），只允许指定邮箱访问。

用自带 Caddy 时，DNS 记录先设成「仅 DNS」（灰色云朵），等证书申请成功后再开代理。

---

## 第一次使用

1. 打开网址，设置**家长密码**，添加孩子。可以直接用默认的 19 个任务作为初始任务。
2. 在「任务」里调整必做 / 选做、每项星星数、每周哪几天要做。
3. **孩子的设备**：家长先在那台设备上登录一次，这台设备就被授权了。然后点右上角「退出家长」，孩子点自己的头像就能进入。没被授权的设备只能看到家长登录。
4. 家长在自己的手机上登录时勾选「30 天内保持登录」。在共用设备上不要勾，2 小时不操作会自动退出，防止孩子自己审核。
5. 手机上「添加到主屏幕」，用起来就像一个 App。

---

## 更新

```bash
cd kids-checkin
git pull
deploy/update-all.sh          # 重建并重启所有实例（只有一个实例也可以用）
```

或者只更新默认实例：`docker compose up -d --build`。数据在 Docker 卷里，更新不会丢。

systemd 方式：`git pull && sudo systemctl restart kids-checkin`。

---

## 给多个家庭各开一套（数据隔离）

同一份代码可以跑多个实例。每个实例有自己的容器、数据卷（数据库）、端口、子域名和家长密码，数据互相看不到。

```bash
cp instances/example.env.sample instances/wang.env
nano instances/wang.env          # APP_PORT=8093（每个实例一个没被占用的端口）
deploy/update-all.sh             # 启动 / 更新默认实例 + instances/ 下的所有实例
```

再给它加一个 Nginx 站点（复制 `deploy/nginx.conf.example`，改域名和端口）和一条 DNS 记录。

实例 `wang` 的容器叫 `kids-checkin-wang-app-1`，数据卷叫 `kids-checkin-wang_appdata`。单独操作这个实例：

```bash
docker compose -p kids-checkin-wang --env-file instances/wang.env logs app
docker compose -p kids-checkin-wang --env-file instances/wang.env stop
```

> 服务器管理员（root）技术上能读到所有实例的数据库文件。在意这一点的家庭，最好自己部署一套。

---

## 备份与恢复

**自动备份**：程序每天在数据目录的 `backups/` 里做一份数据库热备份（`checkin-YYYY-MM-DD.db`），保留 14 天。用环境变量 `BACKUP_KEEP_DAYS` 修改保留天数，设为 `0` 关闭。

这些备份和数据库在同一台机器上，建议再定期复制到别处：

```bash
# 在服务器上做一份即时热备份，拷到当前目录
docker compose exec app python server/app.py backup /data/manual.db
docker compose cp app:/data/manual.db ./checkin-$(date +%F).db

# 在自己电脑上把它拉下来
scp root@你的VPS:~/kids-checkin/checkin-*.db ./
```

**网页导出**：家长 →「设置」→「下载数据备份（JSON）」。

**恢复**：

```bash
docker compose stop app
docker compose cp ./checkin-2026-12-01.db app:/data/checkin.db
docker compose start app
```

自动备份的文件已经在数据卷里，可以直接用：`docker compose exec app cp /data/backups/checkin-2026-12-01.db /data/checkin.db`，再 `docker compose restart app`。

---

## 配置项（环境变量）

在 `docker-compose.yml` 的 `environment` 里，或 systemd 服务文件的 `Environment=` 里设置。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `TZ_NAME` | `Asia/Shanghai` | 时区，决定「今天」是哪天 |
| `PORT` / `HOST` | `8080` / `0.0.0.0` | 监听地址 |
| `DATA_DIR` | `./data`（Docker 里是 `/data`） | 数据库和自动备份目录 |
| `TRUST_PROXY` | `0` | 前面有反向代理时设为 `1`，读取真实 IP 和 https |
| `COOKIE_SECURE` | `auto` | `auto` 时根据代理传来的 https 自动判断 |
| `PARENT_IDLE_MINUTES` | `120` | 家长没勾「保持登录」时的空闲超时 |
| `BACKUP_KEEP_DAYS` | `14` | 自动备份保留天数，`0` 关闭 |
| `ACCESS_LOG` | `0` | 设为 `1` 打印访问日志 |

---

## 常见问题

**打开网址是 502 Bad Gateway**
app 没起来，或者端口不一致。检查 `docker compose ps`、`docker compose logs app`，确认 Nginx 里 `proxy_pass` 的端口和 `.env` 里的 `APP_PORT` 一致。

**登录后马上又退出了**
通常是走了 https 但反向代理没传 `X-Forwarded-Proto`，或者没设 `TRUST_PROXY=1`。

**「今天」的日期不对**
修改 `TZ_NAME`，例如 `America/Los_Angeles`。

**忘记家长密码**
在服务器上重置（孩子和打卡数据都不受影响）：
```bash
docker compose exec app python server/app.py reset-password 新密码
# 不用 Docker 时：cd /opt/kids-checkin && sudo -u checkin DATA_DIR=data python3 server/app.py reset-password 新密码
```
