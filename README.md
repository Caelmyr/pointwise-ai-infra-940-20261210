# 预填张量缓存运输台

## 本地运行

Python 3.11 标准库。命令从工程根目录运行。

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m rackcache --db :memory: demo --chunk 1
PYTHONPATH=src python3 -m rackcache scan samples/plain.kp1 --chunk 3
PYTHONPATH=src python3 -m rackcache bench --records 2000 --chunk 128 --rounds 5
PYTHONPATH=src python3 -m rackcache fuzz --rounds 60 --seed 1360
```

`demo` 接收普通 KP1 带并封存证据，打包一个替换镜像，将其装入旧型节点，再读取量化页。探针页 0 的字节和为 36，页 2 是实际存在的全零页。将数据库从 `:memory:` 换成文件即可跨进程读回节点、交付回执与探针。

## 值班流程

```bash
export PYTHONPATH=src
export RACKCACHE_DB=/tmp/rackcache-demo.db
python3 -m rackcache open '{"tape":"shift-1","model":"sparrow"}'
python3 -m rackcache append @samples/plain-upload.json
python3 -m rackcache capture '{"tape":"shift-1","capture":"seal-1"}'
python3 -m rackcache pack '{"bundle":"image-1","mode":"image","capture":"seal-1"}'
python3 -m rackcache node '{"node":"rack-1","model":"sparrow","profile":"legacy"}'
python3 -m rackcache install '{"ticket":"delivery-1","node":"rack-1","bundle":"image-1"}'
python3 -m rackcache probe '{"job":"read-1","node":"rack-1","slots":[0,1,2]}'
```

读回先前请求用 `receipt` 和 `probe-view`。查看当前状态用新 `probe` job 或 `resident`。`check-install` 根据原回执核对该次装载的页现在是否还在机架。`bundle-out` 的 JSON 可交给另一个数据库的 `bundle-in`。重复演示可选一个新的数据库路径。

`PYTHONPATH=src python3 -m rackcache serve` 在回环地址的 19860 端口提供 JSON 接口。`GET /healthz` 查看状态，`GET /routes` 列出业务入口。CLI 中带 JSON 的命令使用相同字段发往 `POST /api/<命令>`。格式、服务与存储见 [SPEC](docs/SPEC.md) 和 [DESIGN](docs/DESIGN.md)。

## 可选容器运行

已有本地 Python 3.11 镜像时可运行 `docker compose up --build`。挂载的 `/state` 卷存放 SQLite，宿主机用 `127.0.0.1:19860` 访问服务。
