# 主域（fcmediaagent.com）交接 nginx 模板

> 其他团队的源码包部署到本机后，把 `/etc/nginx/sites-enabled/1688-workbench.conf`
> 里的 443 server 块换成下面两套之一（二选一），`nginx -t && systemctl reload nginx`。
> ecom 子域的 ecom.conf 不要动。

## 模板 A：他们的包是静态目录（build 产物）

```nginx
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name fcmediaagent.com;

    ssl_certificate     /etc/letsencrypt/live/fcmediaagent.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/fcmediaagent.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    # ← 改成他们解压出来的目录
    root /opt/fcmedia-site/dist;
    index index.html;

    location / {
        try_files $uri $uri/ /index.html;   # SPA 路由兜底；纯静态可去掉
    }
}
```

## 模板 B：他们的包是带服务的（Node/Python 进程跑在某端口）

```nginx
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name fcmediaagent.com;

    ssl_certificate     /etc/letsencrypt/live/fcmediaagent.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/fcmediaagent.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    client_max_body_size 60m;      # 默认 1m 会挡上传，先放大
    location / {
        # ← 改成他们进程监听的端口
        proxy_pass http://127.0.0.1:9000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;   # 默认 60s 会让慢接口 504
    }
}
```

## 注意

- 80 端口的 server 块（301 跳 https + ACME 校验）**保留不动**。
- 证书 2026-12-23 到期，续期走 80 端口 ACME —— 只要 80 块在、80 对外通，`certbot renew` 照常。
- 改前备份：`cp /etc/nginx/sites-enabled/1688-workbench.conf /root/apex-conf.bak-$(date +%m%d)`
- 回滚 = 把备份 cp 回去 + reload，30 秒的事。
