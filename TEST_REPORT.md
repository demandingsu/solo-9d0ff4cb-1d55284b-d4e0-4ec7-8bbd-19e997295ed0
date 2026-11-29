# 自测报告

环境：Python 3.11.2 / Flask 3.1.3 / pytest 9.2.0 / gunicorn 27.0.1 / SQLite（标准库）。
依赖安装在隔离目录运行，工程代码全部位于 `/workspace`。

## 1. 自动化测试结果

命令：`PYTHONPATH=<隔离依赖目录> python -m pytest tests/ -v`

结果：**18 passed in 0.72s**（11 项算法单测 + 7 项端到端流程测试）。

### 算法层 `tests/test_planner.py`（11 项）

| 用例 | 覆盖点 |
|---|---|
| `test_parse_target_aliases_and_range` | 牌号、R/B、中文别名、越界与非法输入拒绝 |
| `test_validate_rejects_too_many_boards` | n>10 拒绝 |
| `test_independent_all_masks_safe_and_max_batch_is_two` | 全安全构型最大批=全集 |
| `test_trap_mask_unsafe_due_to_red_cycle` | 成环局面判不安全并给出循环路径 |
| `test_trap_max_batch_is_one_and_only_board_two` | 同批不同完工顺序：批{1}不可行、批{2}可行，最大批=1 |
| `test_any_completion_order_safe_for_feasible_batch` | **同批任意几块先换完**：枚举批集合全部子集逐局面验证 |
| `test_three_board_gate_max_batch_two_with_trap_masks` | n=3 确定性夹具，6 个安全/2 个成环局面，最大批 [1,3]，收尾 [2] |
| `test_plan_on_unsafe_mask_reports_reason` | 清单外误换进入死局后重排失败并说明原因 |
| `test_full_mask_is_done` | 全部换完返回空批 |
| `test_mask_roundtrip` | 掩码/牌号集合互转 |
| `test_wrong_hall_termination_is_unsafe` | 红箭头走到蓝展厅判不安全 |

### Web/持久化层 `tests/test_web_flows.py`（7 项，Flask test client + 临时 SQLite）

| 用例 | 覆盖点 |
|---|---|
| `test_index_ok_without_config` | 空库首页可渲染 |
| `test_invalid_config_is_rejected` | 非法录入 flash 报错、不入库 |
| `test_unsafe_full_face_config_is_rejected` | 全新局面走不通的配置被拒绝 |
| `test_full_happy_path_different_completion_orders` | **同批不同完工顺序**：同一清单分别按 [1,2] 与 [2,1] 登记，两种顺序全程无 error，流水顺序与实际一致，清单正常 superseded 收尾 |
| `test_off_plan_swap_causes_withdrawal_but_records_remain` | **偏离清单后的重排（失败支）**：清单是 [2]，实际先换清单外 1 号 → 红路成环；流水保留且 `on_plan=0`，旧清单 `withdrawn` 且原因含“循环”，再次重排仍失败且记录一条不少 |
| `test_valid_deviation_triggers_replan_with_new_plan` | **偏离/未整批完工的重排（成功支）**：清单 [1,2] 只先换 1 号 → 自动重排出新清单 [2]（旧清单 superseded），再换 2 号收工，无 active 清单残留 |
| `test_swap_idempotent_already_swapped_not_flipped_back` | 已换牌重复登记被幂等忽略，不翻回 |

## 2. 真实 HTTP 冒烟（gunicorn 2 worker + WAL，与 Docker 启动命令同款）

本机无 Docker 守护进程，改用与 `Dockerfile` CMD 等价的命令实测：

```
python -m gunicorn --preload --bind 127.0.0.1:8124 --workers 2 wsgi:app
```

- **失败支（TRAP_2 构型）**：录入 → 生成清单 `#1 [2]` → 登记清单外换 1 号，
  页面返回：*“已登记实际换牌 [1]，其中清单外 [1] 已照记。重排失败，记录保留、
  旧清单已撤下，原因：当前局面本身已走不通：1号牌沿红色箭头走入循环
  （1号→2号→1号），到不了展厅”*。库内 `plans.status=withdrawn`、原因一致；
  `swap_log` 保留 `on_plan=0` 记录与备注。
- **成功支（独立牌构型）**：清单 [1,2] → 只登记 1 号 → 自动重排清单 `#3 [2]`
  → 登记 2 号 → “全部牌已换完，收工”，全部清单 superseded、无 active 残留。
- **重启持久化**：kill master 后以同一 DB 文件重启进程（等价容器重启挂命名卷），
  首页仍显示“全部牌已换完”，`swap_log` 2 条、清单状态完整。
- 多 worker 并发下 WAL 模式读写正常，冒烟过程无锁错误。

## 3. 性能实测（n=10 满规模）

| 场景 | 耗时 |
|---|---|
| 全 1024 个局面逐局面安全判定（枚举上界） | 49.0 ms |
| 链式构型出最大批次（结果为 10 块） | 50.1 ms |

规模 n≤10 下为亚百毫秒级，无需更复杂的数据结构。

## 4. 交付前核对

- `docker-compose.yml` YAML 解析通过：服务 `guide-web`、端口 `8000:8000`、
  命名卷 `guide-data:/data`、healthcheck 齐备；`Dockerfile` 含 FROM/CMD/EXPOSE/VOLUME。
- 全量测试 18/18 通过；工作区改动见 git 状态。

## 5. 未能在本机闭环的余项

1. **Docker 镜像未实机构建**：环境无 docker CLI/守护进程且无 root，无法执行
   `docker compose up --build`。Dockerfile 使用标准 `python:3.11-slim` + pip +
   gunicorn，应用已在同版本 gunicorn 多 worker 下实测；待有 Docker 的环境执行
   一次构建即可最终确认。
2. 无鉴权/CSRF 以外的安全加固（内网应用定位），公网部署需前置反代与登录。
3. 算法按题设 n≤10 做指数枚举；放宽规模需重写为增量/SCC 方案（见 README 余项）。
