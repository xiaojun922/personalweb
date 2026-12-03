# 课堂实践示例（简化版）：运行前先在同目录建 .env，写入 DEEPSEEK_API_KEY=你的Key
# 并把第 10 页下载的《报销制度说明.txt》放在同目录（LlamaIndex 那份放 data 文件夹）。
# 代码开头都有 load_dotenv() 读 Key；每份末尾都写了「预期输出」，对得上就是成功。

from dotenv import load_dotenv
load_dotenv()  # 读同目录 .env 里的 DEEPSEEK_API_KEY，漏了这行 Key 读不到、必然报错

from langchain.tools import tool
from langchain.agents import create_agent
from langchain_deepseek import ChatDeepSeek

@tool
def search_policy(keyword: str) -> str:
    """在报销制度说明中按关键词查找原文，如：住宿、审批、发票。"""
    text = open("报销制度说明.txt", encoding="utf-8").read()
    hits = [ln for ln in text.splitlines() if keyword in ln]
    return "\n".join(hits) if hits else "文档未提及"

agent = create_agent(
    model=ChatDeepSeek(model="deepseek-chat"),
    tools=[search_policy],
    system_prompt="只能依据工具查到的制度原文回答，查不到就说文档未提及。",
)

if __name__ == "__main__":
    for q in ["出差住宿标准是多少？", "3000 元的报销谁审批？", "给客户买的礼品能报销吗？"]:
        res = agent.invoke({"messages": [{"role": "user", "content": q}]})
        print("问：", q)
        print("答：", res["messages"][-1].content)
        print("-" * 40)
    # 预期输出：前两问答出制度原文里的标准与审批人；第三问必须回答“文档未提及”——
    # 礼品在制度里根本没写，它要是编出一个礼品报销标准，就是失败。
