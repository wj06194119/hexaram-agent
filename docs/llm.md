# 大模型接入说明

## 请求边界

首页只读取配置和提示词，缺少模型配置时仍可离线查询。客户端从进程环境或项目根目录的 `.env` 读取 [三项模型配置和网络参数](../README.md#可选配置)。请核对 API 根地址和服务商，远程服务应使用 HTTPS。不要把密钥放进 URL、提示词或日志。

普通测试必须传入 `httpx.MockTransport`，测试套件会阻止 HTTPX 的真实网络传输。仅在用户明确确认真实请求后，调用方才可使用 `LLMClient(allow_real=True)`。创建客户端只读取配置和提示词，调用下列方法才发送请求。一次真实连接检查也可能计费。

| 方法 | 行为 |
| --- | --- |
| `complete(question)` | 发送系统提示词与单轮用户输入，返回非空文本 |
| `complete_structured(question, schema)` | 传入 Pydantic 模型类，返回校验通过的模型实例 |
| `check_connection()` | 只发一次[连接检查提示词](../prompts/connection_check.md)，不重试。仅当去掉首尾空白后等于 OK 时返回 True。其他正常回复返回 False，请求错误仍抛出异常 |

系统提示词从 [system_prompt.md](../prompts/system_prompt.md) 读取，修改后重新创建客户端。结构化请求会把模型的 JSON Schema 填入 [structured_output.md](../prompts/structured_output.md)，并要求服务支持 `response_format={"type":"json_object"}`。不支持此参数的服务可能返回请求错误，程序不会自动切换提供商或改发第二次普通请求。

## 失败处理

默认网络超时 30 秒。SDK 对连接、读取、写入和等待连接池分别应用超时。超时和暂时性故障可能触发退避重试，因此总耗时可以超过 30 秒。默认最多重试 2 次，配置 `LLM_MAX_RETRIES=0` 可限制为一次尝试。结构错误不会触发额外的模型调用。

| 异常 | 处理建议 |
| --- | --- |
| LLMConfigError | 检查缺少的配置项、地址、提示词和是否已获真实请求授权 |
| LLMTimeoutError | 提示网络或服务超时，保留本地查询 |
| LLMRequestError | 根据 status_code 处理认证失败、权限不足、限流等问题。连接失败时可能没有状态码 |
| LLMOutputError | 回复为空、被截断、被拒绝或不符合 JSON 模型时停止使用该回复，不据此执行任何操作 |

以上异常均继承 `LLMError`。结构化校验会拒绝多余字段、重复字段和错误类型。校验通过只说明数据结构符合预期，后续仍需用知识库核对事实和来源。

## 当前验证范围

[离线测试](../tests/test_llm.py) 使用模拟服务验证 SDK 调用链。[网页测试](../tests/test_startup.py) 使用模拟响应覆盖 DeepSeek 开关、意图提取、工具选择及异常回退。连接检查成功仅说明该次短提示得到预期响应。真实对局的结构化输出、延迟和费用需另行验证。
