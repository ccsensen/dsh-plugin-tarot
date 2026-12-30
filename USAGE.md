# 塔罗插件使用说明

适用于本地 DSH 或标准 MCP 客户端。支持韦特／黄金黎明 78 张牌，开放现状阻碍建议、过去现在未来、关系七张、双方案比较、凯尔特十字和生命之树六种牌阵。每个客户端选择一个入口，避免重复注册。

## 安装

使用 Python 3.12 和 Node.js 22 或更高版本。从本仓库根目录执行以下命令。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
export TAROT_PLUGIN_PYTHON="$PWD/.venv/bin/python"
```

DSH 原生入口为 `index.mjs`，对应 DSH 0.2.1-rc.5 和 0.3.0-rc.2。插件配置见 package.json 和 cordis.patch.yml。若插件安装在其他位置，请在启动 DSH 的环境里设置 TAROT_PLUGIN_PYTHON。插件会先采用该变量，再查找插件目录下的 .venv，最后尝试 python3。

标准 MCP 入口为 `mcp.mjs`，采用 stdio 通信。将以下配置的两个绝对路径换成本机路径。图形客户端若找不到 Node.js，请把 command 换成 node 的绝对路径。

```json
{
  "mcpServers": {
    "tarot": {
      "command": "node",
      "args": ["/absolute/path/dsh-plugin-tarot/mcp.mjs"],
      "env": {
        "TAROT_PLUGIN_PYTHON": "/absolute/path/dsh-plugin-tarot/.venv/bin/python",
        "TAROT_PLUGIN_PROFILE": "personal"
      }
    }
  }
}
```

## 解读模式与数据流向

默认 `TAROT_PLUGIN_MODE=local`。插件在本机选阵、抽牌，根据实抽方向、牌位、组合和元素生成结构化规则摘要，由客户端模型结合用户问题组织答复。输出标记为 `local_rules`。普通请求未指定牌阵时沿用默认的凯尔特十字，规则推荐单独展示。只提供 A/B 选项时保留默认牌阵，在 additional_analysis.analysis.spread_selection 中单独给出建议。显式提供 time_range 时按规则选阵，指定牌阵和原盘追问仍按指定的牌阵执行。插件本身不访问模型接口，客户端仍会按自身设置处理对话及工具结果。

可选的独立解读模式为 `TAROT_PLUGIN_MODE=model`。在启动客户端前，单独提供以下三个环境变量。请使用受信任的服务，不要将密钥写入代码或提交到仓库。

| 环境变量 | 用途 |
| --- | --- |
| TAROT_PLUGIN_BASE_URL | 支持 Chat Completions、JSON 对象输出和关闭深度思考参数的 HTTPS 服务根地址 |
| TAROT_PLUGIN_MODEL | 服务支持的模型名 |
| TAROT_PLUGIN_API_KEY | 该服务的访问密钥 |

独立模式会把问题、相关背景、牌面、知识依据和必要的既往报告发送到指定服务，也可能调用该模型辅助选阵。配置不完整时会在抽牌前报错。模型输出异常时保留已验证的牌阵和规则计算快照，可用原记录编号重试解读。解读失败时不能沿用旧报告冒充本轮结果。

## 工具和使用示例

| 工具 | 功能 |
| --- | --- |
| tarot_read_v1 | 自动选阵或按指定模板起牌，支持正逆位、观察周期、同盘追问和明确重抽 |
| tarot__result_read | 按 record_id 读取某一次结果，用 pointer 或 pointers 指定所需字段 |
| tarot__history | 在当前分区按 query 查询牌阵，返回最新记录编号及是否仍可追问 |
| tarot__retry | 使用一次失败解读的 record_id，在有效期内重试原牌阵解读 |
| tarot__check_reply | 按 record_id 校对拟回复 text 中可识别的正逆位、邻接关系和趋势日期 |

首次调用 tarot_read_v1 可以只提供问题。明确要求比较两个方案时建议同时提供 option_a 和 option_b。

```json
{"question":"接下来三个月的工作重点是什么？","scene":"career","time_range":{"months":3}}
```

追问同一件事时使用起牌结果中的 cast_id。

```json
{"question":"接下来应优先做什么？","followup_cast_id":"替换为原牌阵编号"}
```

- 同一分区内，未传 `time_range` 时按牌组、牌阵和正逆位策略复用一小时，换题也可能复用。明确指代原牌时才自动绑定原盘，泛问按正常选阵流程处理。当前会话从未抽牌、没有指定原盘且允许抽牌时，按正常选阵流程处理。存在多副有效牌阵时按原问题、阵名或模板编号匹配，无法唯一确定时先询问。已过期的牌阵或无法核验的编号不会触发自动新抽。追问不延长有效期，过期后仍可查历史。重新抽牌需提供 `parent_cast_id` 和 `recast_reason`。
- 从问题识别的观察期用于附加分析，保留原始背景。显式传入 `time_range` 时按具体事项和观察期匹配原盘，背景与追加的观察期说明合计最多 8000 字符。
- 标准 MCP 可补充 user_text 表示本轮原话。同一请求重试时保持 turn_id 和参数不变。不同轮次使用新的编号。DSH 原生入口自动读取当前会话和本轮用户原话。
- record_id 标识一次解读，cast_id 标识一张牌阵。大结果的字段目录见 available_pointers。可用 /result/original_json/facts/cards 查看抽牌，用 /result/original_json/report/per_card 查看逐牌解读。members 是下一层字段名，使用 next_cursor 续读同一路径。
- 回复校对需要客户端或模型主动调用。详情见 [塔罗方法](skills/method.md)。

## 本机记录

默认在 `~/.local/share/dsh-plugin-tarot/<分区摘要>/` 中以明文 SQLite 保存问题、背景、牌阵和解读历史。可通过 TAROT_PLUGIN_DATA_DIR 指定仓库外的绝对路径。DSH 以配置标识和会话分区，标准 MCP 按 TAROT_PLUGIN_PROFILE 分区，默认为 local。两个入口的记录分开保存。分区仅适用于本地整理，不要让多个用户共用同一账号或数据目录。

## 离线测试

在仓库根目录执行。测试使用临时数据目录和模拟模型响应。

```sh
PYTHONPATH=runtime .venv/bin/python -m unittest discover -s tests -t .
npm test
```

## 兼容与回读

原有调用无需开关。DSH 的 `result_meta.source_record` 指向当前会话的 `rp_` 快照，按 `pointer`、`pointers` 或字符串 `selection` 读取。分页文件保存在插件数据目录的 `result-pages` 下。旧插件的 SQLite 记录仍可用原编号读取，标准 MCP 保留本地分页格式。不同安装和会话之间不能直接混用记录编号。

附加结果在 `additional_analysis.analysis` 中。超长内容按 `additional_analysis_ref` 的编号和路径续读。旧记录可以没有附加字段。



## DSH 原有会话的历史回读

DSH 原生入口沿用原有工具名和参数。分页优先读插件自己的记录。只有本地文件不存在时，才按 DSH 当前会话授权信息，从原工作目录的 `.hecrs-results` 只读加载对应的 `rp_` 快照。插件校验会话、工具和内容摘要，保留原分页路径。跨机器使用需要宿主能访问原会话目录。单独复制编号或修改插件数据目录无法共享历史。

塔罗按原牌阵编号追问或重抽。明确追问且未指定编号时，合并本地和当前会话旧快照中的候选牌阵，按原问题、牌阵名称或模板编号匹配。明确指定的原牌阵已过期或被替换时，返回 TAROT_FOLLOWUP_EXPIRED。未指明牌阵时也会核对最近一次成功解读的牌阵，追问不会延长原牌阵有效期。多副有效牌阵无法唯一确定时请用户澄清，不自动抽新牌。主项目原牌阵仍由原服务校验归属和有效期。

自动查找历史时，插件逐个校验快照，每批最多 512 个文件、合计最多 64 MiB。超过任一批次上限会复核当前会话授权并继续读取，所有批次检查完毕后再选择原盘。单个快照仍不得超过 64 MiB。

业务请求只在主项目托管的 DSH 会话中使用已有的 Hub 配置。会话的 `index.json` 必须有效，地址与宿主 `HECRS_HUB_URL` 一致。通过既有 `/plugins/invoke` 发送请求参数和本轮授权，由原服务执行业务校验。Hub 拒绝或不可用时不自动改为新起盘。独立安装无需配置公司服务，标准 MCP 直连仍使用本地存储。没有原会话文件和授权时无法访问主项目历史。

## 私有资料与只读挂载

计算需要单独安装的资料包，默认从仓库同级的 `mcp-data/tarot/v1.0.0/` 读取。请保留清单和各子目录的相对位置。
启动 DSH 或 MCP 客户端时可给插件进程设置 `MCP_DATA_ROOT`，指向三个资料目录的共同上级绝对路径。
指定路径后不会回退。资料缺失、版本或校验不符将停止相关读取。运行记录和数据库应使用单独的可写目录。
容器示例中，宿主机通过 `PRIVATE_DATA_DIR` 指定资料根目录。容器用户需要目录遍历和文件读取权限。

```yaml
environment:
  MCP_DATA_ROOT: /app/mcp-data
volumes:
  - type: bind
    source: ${PRIVATE_DATA_DIR:?set PRIVATE_DATA_DIR}/tarot
    target: /app/mcp-data/tarot
    read_only: true
    bind:
      create_host_path: false
```

解读文案及方法示例由同版本的 `interpretation/reading-copy.json` 提供。请将此文件与 `manifest.json` 随资料包一并部署。更新资料时同步更新清单并重启插件。仅在受信任的环境运行，查证结果、解读输入和历史记录可能包含受限内容。
