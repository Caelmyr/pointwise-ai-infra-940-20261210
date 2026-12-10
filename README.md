# 预填张量缓存运输台

## 本地运行

Python 3.11 标准库。命令从工程根目录运行。

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m rackcache --db :memory: demo --chunk 1
PYTHONPATH=src python3 -m rackcache scan samples/plain.kp1 --chunk 3
PYTHONPATH=src python3 -m rackcache scan samples/compressed.kp1 --chunk 3
PYTHONPATH=src python3 -m rackcache bench --records 2000 --chunk 128 --rounds 5
PYTHONPATH=src python3 -m rackcache fuzz --rounds 60 --seed 1360
# 压缩页片 KP1-C 全流程复验（构造带、小块/逐字节/随机切分、重启续传、
# 自动出件、双节点装载、反例冲突、淘汰后按回执补页、重启与负例）：
python3 scripts/verify_c_tape.py
# 等价入口：PYTHONPATH=src python3 -m rackcache verify-c [--json] [--db PATH]
```

`demo` 接收普通 KP1 带并封存证据，打包一个替换镜像，将其装入旧型节点，再读取量化页。探针页 0 的字节和为 36，页 2 是实际存在的全零页。将数据库从 `:memory:` 换成文件即可跨进程读回节点、交付回执与探针。

`scripts/verify_c_tape.py` 是压缩页片带的可重跑验收入口（仅 Python 3.11 标准库、离线）。它默认在临时目录新建 SQLite，按任务样例构造含三个可信 C 成员与一个可隔离坏成员的带（首个成员含 `F 0 0 0102030405` 与 `F 1 0 aabb`，坏成员后是 `F 0 3 0405060708`，另一成员写全零页 2），以随机小块上传并断言：页 0 跨成员拼成 `0102030405060708`、页 1 仅两字节判为不完整、坏成员按原压缩区间隔离且 `Z=4`；整带/逐字节/随机切分与多次重启续传的封存结果、范围、隔离记录完全一致。随后 `dispatch` 自动选择 `fragment-overlay-v1` 叠加策略出件（同带改名/换封存名只读回同一件），装到空旧机（legacy，叠加被拒且机架不变）和带预热页 1 `aabbccddeeff0011` 的增量机（modern，叠加保留页 1），`probe` 读到 0/1/2 三页（分数 36/1292/0，合计 1328）。把 `0405060708` 改成 `ff05060708` 的反例仍 `Z=4`，但页 0 在偏移 3 冲突、不再出件。最后淘汰 modern 的页 0、重启数据库，用原回执 `repair` 只补页 0 并再次探测；对未交付的页 1、另一台节点、仍在位的页 0 的补写全部被拒且状态不变，重复补写请求只生效一次。脚本退出码 0 表示全部检查通过，`--json` 输出完整报告（含数据库路径）。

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

压缩页片带（含 `C` 记录）走同一条接收/封存路线，出件改用免挑模式的自动策略，补页用回执操作：

```bash
export PYTHONPATH=src
export RACKCACHE_DB=/tmp/rackcache-c.db
python3 -m rackcache open '{"tape":"shift-c","model":"sparrow"}'
# append 的 data 是整段或分片的十六进制；C 成员按外层声明长度成帧，可任意切分
python3 -m rackcache append @samples/compressed-upload.json
python3 -m rackcache capture '{"tape":"shift-c","capture":"seal-c-1"}'
# fragment-overlay-v1：只把八字节全覆盖且无冲突的页打成叠加包，每源带只签出一件
python3 -m rackcache dispatch '{"capture":"seal-c-1","bundle":"delivery-c-1"}'
python3 -m rackcache node '{"node":"modern-1","model":"sparrow","profile":"modern","pages":{"1":"aabbccddeeff0011"}}'
python3 -m rackcache install '{"ticket":"load-c-1","bundle":"delivery-c-1","node":"modern-1"}'
python3 -m rackcache probe '{"job":"read-c-1","node":"modern-1","slots":[0,1,2]}'
# 页 0 被缓存压力淘汰后，持原回执按请求号补回（重送同 request 只生效一次）
python3 -m rackcache evict '{"node":"modern-1","slot":0}'
python3 -m rackcache repair '{"request":"repair-c-0","ticket":"load-c-1","slot":0}'
python3 -m rackcache repair-view '{"request":"repair-c-0"}'
python3 -m rackcache probe '{"job":"read-c-after-repair","node":"modern-1","slots":[0,1,2]}'
```

`dispatch` 对同一源带的重复提交（包括换封存名/出件名）读回同一件；`repair` 拒绝补回执未写入的槽（如叠加保留的预热页）、拒绝换节点、拒绝覆盖仍在位的页。端到端样例与全部断言见 `scripts/verify_c_tape.py`。

`PYTHONPATH=src python3 -m rackcache serve` 在回环地址的 19860 端口提供 JSON 接口。`GET /healthz` 查看状态，`GET /routes` 列出业务入口。CLI 中带 JSON 的命令使用相同字段发往 `POST /api/<命令>`。格式、服务与存储见 [SPEC](docs/SPEC.md) 和 [DESIGN](docs/DESIGN.md)。

## 可选容器运行

已有本地 Python 3.11 镜像时可运行 `docker compose up --build`。挂载的 `/state` 卷存放 SQLite，宿主机用 `127.0.0.1:19860` 访问服务。
