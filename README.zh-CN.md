<p align="center">
  <a href="https://github.com/mem0ai/mem0">
    <img src="docs/images/banner-sm.png" width="800px" alt="Mem0 - 个性化 AI 的记忆层">
  </a>
</p>

<p align="center" style="display: flex; justify-content: center; gap: 20px; align-items: center;">
  <a href="https://trendshift.io/repositories/11194" target="blank">
    <img src="https://trendshift.io/api/badge/repositories/11194" alt="mem0ai%2Fmem0 | Trendshift" width="250" height="55"/>
  </a>
</p>

<p align="center">
  <a href="https://mem0.ai">了解更多</a>
  ·
  <a href="https://mem0.dev/DiG">加入 Discord</a>
  ·
  <a href="https://mem0.dev/demo">演示</a>
  ·
  <a href="./README.md">English</a>
</p>

<p align="center">
  <a href="https://mem0.dev/DiG">
    <img src="https://img.shields.io/badge/Discord-%235865F2.svg?&logo=discord&logoColor=white" alt="Mem0 Discord">
  </a>
  <a href="https://pepy.tech/project/mem0ai">
    <img src="https://img.shields.io/pypi/dm/mem0ai" alt="Mem0 PyPI - 下载量">
  </a>
  <a href="https://github.com/mem0ai/mem0">
    <img src="https://img.shields.io/github/commit-activity/m/mem0ai/mem0?style=flat-square" alt="GitHub 提交活动">
  </a>
  <a href="https://pypi.org/project/mem0ai" target="blank">
    <img src="https://img.shields.io/pypi/v/mem0ai?color=%2334D058&label=pypi%20package" alt="包版本">
  </a>
  <a href="https://www.npmjs.com/package/mem0ai" target="blank">
    <img src="https://img.shields.io/npm/v/mem0ai" alt="Npm 包">
  </a>
  <a href="https://www.ycombinator.com/companies/mem0">
    <img src="https://img.shields.io/badge/Y%20Combinator-S24-orange?style=flat-square" alt="Y Combinator S24">
  </a>
</p>

<p align="center">
  <a href="https://mem0.ai/research"><strong>📄 Mem0 节省 token 的记忆算法基准测试 →</strong></a>
</p>

## 新记忆算法（2026 年 4 月）

| 基准 | 旧 | 新  | Tokens  | 延迟 p50  |
| --- | --- | --- | --- | --- |
| **LoCoMo** | 71.4 | **92.5** | 7.0K  | 0.88s  |
| **LongMemEval** | 67.8 | **94.4** | 6.8K  | 1.09s  |
| **BEAM (1M)** | — | **64.1** | 6.7K  | 1.00s  |
| **BEAM (10M)** | — | **48.6** | 6.9K  | 1.05s  |

所有基准都在同一套接近生产环境的模型栈上运行。单次检索（一次调用、无智能体循环），检索预算为 top_200。分数反映的是 Mem0 托管平台的表现，其中包含开源 SDK 没有的专有优化；开源用户应预期方向相近的提升，但数字不会完全相同。

**变化内容：**
- **单次 ADD-only 提取** -- 一次 LLM 调用，无 UPDATE/DELETE。记忆不断累积，不会被覆盖。
- **智能体生成的事实是一等公民** -- 当智能体确认某个动作时，该信息会以同等权重存储。
- **实体链接** -- 提取实体、做嵌入，并跨记忆链接，用于检索增强。
- **多信号检索** -- 语义、BM25 关键词和实体匹配并行打分后融合。
- **时序推理** -- 带时间感知的检索，会为关于当前状态、过去事件和未来计划的问题排对日期对应的实例。

升级说明见[迁移指南](https://docs.mem0.ai/migration/oss-v2-to-v3)。[评估框架](https://github.com/mem0ai/memory-benchmarks)已开源，任何人都可以复现这些数字。

## 研究亮点
- **LoCoMo 92.5** -- 比上一代算法高 21 分
- **LongMemEval 94.4** -- 高 27 分，助手记忆召回达 98.2
- **BEAM (1M) 64.1** -- 百万 token 规模的生产级记忆评估
- [阅读完整论文](https://mem0.ai/research)

# 介绍

[Mem0](https://mem0.ai)（读作 "mem-zero"）为 AI 助手和智能体提供智能记忆层，实现个性化 AI 交互。它记住用户偏好、适应个人需求，并随时间持续学习——非常适合客服聊天机器人、AI 助手和自主系统。

### 核心功能与使用场景

**核心能力：**
- **多层记忆**：无缝保留用户、会话和智能体状态，带自适应个性化
- **对开发者友好**：直观的 API、跨平台 SDK，以及全托管服务选项

**应用场景：**
- **AI 助手**：一致的、带上下文的对话
- **客户支持**：召回过往工单和用户历史，提供定制化帮助
- **医疗健康**：跟踪患者偏好和历史，提供个性化护理
- **生产力与游戏**：根据用户行为自适应工作流和环境

## 🚀 快速入门指南 <a name="quickstart"></a>

### 以智能体身份注册

AI 智能体可以在五秒内铸造一个可用的 Mem0 API key——无需邮箱、无需控制台、无需验证码。端到端四条命令：

```bash
# 1. Install
npm install -g @mem0/cli      # or: pip install mem0-cli

# 2. Sign up as an agent (replace `claude-code` with your name)
mem0 init --agent --agent-caller claude-code

# 3. Add a memory
mem0 add "I am using mem0"

# 4. Search
mem0 search "am I using mem0"
```

真人所有者之后可以用 `mem0 init --email <their-email>` 认领该账号——同一个 key，记忆保留。完整指南：[以智能体身份注册](https://docs.mem0.ai/platform/agent-signup)。

| | 库 | 自托管服务器 | 云平台 |
|---|---------|-------------------|----------------|
| **最适合** | 测试、原型 | 在自有基础设施上运行的团队 | 零运维生产使用 |
| **安装** | `pip install mem0ai` | `docker compose up` | 在 [app.mem0.ai](https://app.mem0.ai?utm_source=oss&utm_medium=readme) 注册 |
| **控制台** | -- | [有](https://docs.mem0.ai/open-source/setup) | 有 |
| **认证与 API Keys** | -- | 有 | 有 |
| **高级功能** | -- | 预告版 | 全部包含 |

只是测试？用库。给团队做？自托管。想要零运维？上云。

### 库（pip / npm）

```bash
pip install mem0ai
```

如需带 BM25 关键词匹配和实体提取的增强混合搜索，安装 NLP 支持：

```bash
pip install mem0ai[nlp]
python -m spacy download en_core_web_sm
```

通过 npm 安装 SDK：

```bash
npm install mem0ai
```

### 自托管服务器

> **注意：** 自托管默认开启认证。从无认证的旧版本升级？设置 `ADMIN_API_KEY`、通过向导注册管理员，或仅在本地开发时用 `AUTH_DISABLED=true`。见[升级说明](https://docs.mem0.ai/open-source/setup#upgrade-notes)。

```bash
# Recommended: one command — start the stack, create an admin, issue the first API key.
cd server && make bootstrap

# Manual: start the stack and finish setup via the browser wizard.
cd server && docker compose up -d    # http://localhost:3000
```

配置见[自托管文档](https://docs.mem0.ai/open-source/overview)。

### 云平台

1. 在 [Mem0 Platform](https://app.mem0.ai?utm_source=oss&utm_medium=readme) 注册
2. 通过 SDK 或 API keys 接入记忆层
3. 使用托管 Qdrant 向量？见 [Platform 迁移指南](https://docs.mem0.ai/migration/oss-to-platform)，将其导入 Mem0 Platform。

### CLI

在终端管理记忆：

```bash
npm install -g @mem0/cli   # or: pip install mem0-cli

mem0 init
mem0 add "Prefers dark mode and vim keybindings" --user-id alice
mem0 search "What does Alice prefer?" --user-id alice
```

完整命令参考见 [CLI 文档](https://docs.mem0.ai/platform/cli)。

### 智能体技能

教你的 AI 编程助手（Claude Code、Codex、Cursor、Windsurf、OpenCode、OpenClaw，以及任何支持 skills 标准的工具）如何用 Mem0 构建。分两类：

**参考技能 — 常驻开启**（SDK 知识加载进助手上下文）：

```bash
npx skills add https://github.com/mem0ai/mem0 --skill mem0
npx skills add https://github.com/mem0ai/mem0 --skill mem0-cli
npx skills add https://github.com/mem0ai/mem0 --skill mem0-vercel-ai-sdk
```

**流水线技能 — 按需运行**（在已有仓库中执行端到端工作流）：

```bash
npx skills add https://github.com/mem0ai/mem0 --skill mem0-integrate
npx skills add https://github.com/mem0ai/mem0 --skill mem0-test-integration
npx skills add https://github.com/mem0ai/mem0 --skill mem0-oss-to-platform
```

用 `/mem0-integrate` 以测试优先的流水线把 Mem0 接入已有仓库，再用 `/mem0-test-integration` 验证。用 `/mem0-oss-to-platform` 把已有项目从 Mem0 OSS 迁移到托管 Platform SDK。完整图景见[技能目录](./skills/)或 [Vibecoding with Mem0](https://docs.mem0.ai/vibecoding)。

### 基本用法

Mem0 需要 LLM 才能运行，默认使用 OpenAI 的 `gpt-6-luna`。不过它支持多种 LLM；详情见[支持的 LLM 文档](https://docs.mem0.ai/components/llms/overview)。

Mem0 默认使用 OpenAI 的 `text-embedding-3-small` 作为嵌入模型。如需最佳效果的混合搜索（语义 + 关键词 + 实体增强），我们建议至少使用 [Qwen 600M](https://huggingface.co/Alibaba-NLP/gte-Qwen2-1.5B-instruct) 或同等嵌入模型。配置见[支持的嵌入模型](https://docs.mem0.ai/components/embedders/overview)。

第一步是实例化记忆：

```python
from openai import OpenAI
from mem0 import Memory

openai_client = OpenAI()
memory = Memory()

def chat_with_memories(message: str, user_id: str = "default_user") -> str:
    # Retrieve relevant memories
    relevant_memories = memory.search(query=message, filters={"user_id": user_id}, top_k=3)
    memories_str = "\n".join(f"- {entry['memory']}" for entry in relevant_memories["results"])

    # Generate Assistant response
    system_prompt = f"You are a helpful AI. Answer the question based on query and memories.\nUser Memories:\n{memories_str}"
    messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": message}]
    response = openai_client.chat.completions.create(model="gpt-6-luna", messages=messages)
    assistant_response = response.choices[0].message.content

    # Create new memories from the conversation
    messages.append({"role": "assistant", "content": assistant_response})
    memory.add(messages, user_id=user_id)

    return assistant_response

def main():
    print("Chat with AI (type 'exit' to quit)")
    while True:
        user_input = input("You: ").strip()
        if user_input.lower() == 'exit':
            print("Goodbye!")
            break
        print(f"AI: {chat_with_memories(user_input)}")

if __name__ == "__main__":
    main()
```

详细集成步骤见[快速入门](https://docs.mem0.ai/quickstart)和 [API 参考](https://docs.mem0.ai/api-reference)。

## 🔗 集成与演示

- **带记忆的 ChatGPT**：由 Mem0 驱动的个性化聊天（[在线演示](https://mem0.dev/demo)）
- **浏览器扩展**：跨 ChatGPT、Perplexity 和 Claude 存储记忆（[Chrome 扩展](https://chromewebstore.google.com/detail/onihkkbipkfeijkadecaafbgagkhglop?utm_source=item-share-cb)）
- **Langgraph 支持**：用 Langgraph + Mem0 构建客服机器人（[指南](https://docs.mem0.ai/integrations/langgraph)）
- **CrewAI 集成**：为 CrewAI 输出定制记忆（[示例](https://docs.mem0.ai/integrations/crewai)）

## 📚 文档与支持

- 完整文档：https://docs.mem0.ai
- 社区：[Discord](https://mem0.dev/DiG) · [X (formerly Twitter)](https://x.com/mem0ai)
- 联系：founders@mem0.ai

## 引用

我们现在有一篇可引用的论文：

```bibtex
@article{mem0,
  title={Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory},
  author={Chhikara, Prateek and Khant, Dev and Aryan, Saket and Singh, Taranjeet and Yadav, Deshraj},
  journal={arXiv preprint arXiv:2504.19413},
  year={2025}
}
```

## ⚖️ 许可证

Apache 2.0 — 详情见 [LICENSE](https://github.com/mem0ai/mem0/blob/main/LICENSE) 文件。
