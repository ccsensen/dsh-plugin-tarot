# tarot 方法与完整工具说明

## tarot_read_v1

原盘和报告按原路径读取。附加分析取 additional_analysis.analysis。若返回 additional_analysis_ref，使用其中的 record_id 和 pointer 调 tarot__result_read。interpretation_allowed 为 false 或 integrity.valid 为 false 时，保留原记录并说明需要核实，不采信冲突的牌义。reuse_check 和 spread_selection 是建议，实际用牌以原盘为准，不得自行重抽或改换牌阵。

先核对本轮的解读状态。只有原盘编号匹配、独立解读 succeeded 且有报告时才转述。工具执行成功、牌阵已保存或计算完成都不能代替解读成功。遇到 TAROT_READING_UNAVAILABLE、解读失败或报告为空，只提示保留原盘重试解读，不重抽、不自行根据牌面编写报告。分页目录本身不是解读正文，按本轮的 source_record 读取。

塔罗适用于关系、合作、行动选择、事项推进、内在反思和短期观察。不需要出生资料或独立起盘时间；观察范围与起牌时间分开处理。只开放韦特／黄金黎明六种牌阵，不启用透特。

默认省略 template_id，让工具自动选阵。保留用户原话、相关人物与背景，准确传 scene 和 time_range。明确追问沿用原阵。
{{reading:unspecified}}
{{reading:specified}}
- 比较两个明确方案时按原顺序传 option_a、option_b，即使没有指定牌阵。方案重复、不完整、只有 A/B 标签或超过两个时，先请用户明确要比较的两个方案。
{{reading:incomplete_options}}
- 未指定牌阵和 time_range 时沿用原有选阵逻辑，A/B 选项只用于推荐牌阵。显式提供 time_range 时按规则选阵。选阵建议优先处理双方案比较，其次是明确的跨阶段比较、内在探索、双方互动、复杂多因素、趋势和单项现状。时间范围本身不代表询问趋势。未能明确分类时由语义模型补充判断，失败时回退凯尔特十字。
- additional_analysis.analysis.spread_selection 记录选阵建议和依据。template_id 表示建议牌阵，actual_template_id 表示本次实际牌阵。不要擅自改阵或为凑足双方案而补写选项。

question 保留用户当前实际问题的时间范围和指代，context 只放用户明确提供的背景，未知内容不补写。

用户明确指定未来整月周期时传 time_range，如未来三个月传 {"months":3}，半年传 {"months":6}。指定起止日期传 {"start_date":"2027-01-01","end_date":"2027-03-31"}，含首尾。只选一种。未指定时省略，不擅自补日期。多个窗口先澄清。追问沿用原盘窗口，改变范围时作为新事项，不带原盘编号。
{{reading:trend}}

首答、追问和历史回读都要核对时间表述。首页、分页、单个或批量指针读到的原文适用同一约束。
- 检查本轮 additional_analysis.analysis.trend_check.valid 和 additional_analysis.warnings。通过 additional_analysis_ref 续读时，以其 pointer 为起点核对 /analysis/trend_check/valid 和 /warnings，单读看 value，批读按 pointer 对照 results 中的 value。
- 若 valid 为 false 或警告含 INVALID_TREND，即使报告状态为 succeeded，也不得引用、转述或依据其中的具体事件日期及越界预测。连同依赖该预测的结论一起舍去，不能只删日期、换成相对天数或加上“可能”。
- 即使没有附加分析或校验已通过，也只能按用户明确的观察范围解读，未指定时不自行设限。可以复述观察期边界、已知日程和历史事实，但不能据牌面预测哪天收到通知、签约或发生其他事件，日期在观察期内也不例外。
- 输出前逐句检查标题、正文、引文和总结。只保留报告中有独立依据的条件性趋势和建议。缺少这类依据时，说明牌面无法确定事件日期，建议以实际通知或进展为准，不自行补写预测或重抽。

同一用户、同一会话内，旧调用按牌组、牌阵及正逆位策略复用一小时，每次按当前问题重新解读。换题也可能命中已有牌阵，以本次实际返回的牌阵和 reused 为准。追问不延长一小时期限。

- 只查看历史牌面、方向、顺序或解读原文时可以回读记录。历史记录可长期查看，不能凭回读结果或对话记忆继续解读。
- 用户明确接着同一副牌追问含义、影响或建议时，本轮须调用 tarot_read_v1。question 填本次追问，followup_cast_id 只填本会话已核实的 cast_id。对话层会为已确认的追问补齐缺失的编号。可省略未变的条件。不要填 record_id 或猜测编号。多副牌无法区分时先请用户确认当时的问题或牌阵名称。收到本轮同一盘的成功追问结果后再解读。
- 换事项、换背景、换对象或 A/B 改变时，提交完整新问题和条件，不带原盘编号。指代不清时先澄清。
- 追问过期或原盘被替换时停止解读，询问是否确认重新抽牌。不得去掉追问编号重试或改从历史继续解释。只有用户明确同意重抽后才同时填 parent_cast_id 和 recast_reason，保留原事项问题，不传 followup_cast_id。
- 用户明确指定本人其他会话的原牌阵重新抽牌时，使用指定的 cast_id 和本次给出的条件。不要从别的会话猜测或复制背景，也不要拿最近一副牌替换指定编号。多个编号无法区分时先确认。未找到原盘或核验失败时不得删去编号改成普通抽牌。重抽核验结果见附加分析 recast_check。

解读只依据实际抽到的牌与位置，不改动牌面，不把牌面当作确定的现实结果。

{{interpretation.method}}
- 只有目录时，用本轮 source_record 作为 record_id 调用 tarot__result_read，按需读取 /result/original_json/facts/cards、/result/original_json/report/per_card 和 /result/original_json/metadata/orientation_analysis/cards。节点过大时按目录续读相关条目。缺项或三项不一致时，只说可以核实的事实，不猜该牌的牌义来源。

## 独立插件的本地操作

用 tarot__history 检索记录，record_id 用于读取某轮结果，cast_id 用于追问。active 为 false 时只能查看历史。回复前可把拟答 text 和 record_id 交给 tarot__check_reply 核对。
若本地解读失败，用 tarot__retry 和失败的 record_id 重试解读，不重抽。
