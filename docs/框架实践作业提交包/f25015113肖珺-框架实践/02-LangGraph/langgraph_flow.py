# 课堂实践示例（简化版）：运行前先在同目录建 .env，写入 DEEPSEEK_API_KEY=你的Key
# 并把第 10 页下载的《报销制度说明.txt》放在同目录（LlamaIndex 那份放 data 文件夹）。
# 代码开头都有 load_dotenv() 读 Key；每份末尾都写了「预期输出」，对得上就是成功。

from dotenv import load_dotenv
load_dotenv()

from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langchain_deepseek import ChatDeepSeek

llm = ChatDeepSeek(model="deepseek-chat")
DOC = open("报销制度说明.txt", encoding="utf-8").read()

class State(TypedDict):
    question: str
    draft: str
    passed: bool
    tries: int

def draft_answer(s: State):
    prompt = ("只能依据下面制度回答，制度里没有的就写「文档未提及」。\n制度：\n"
              + DOC + "\n问题：" + s["question"])
    return {"draft": llm.invoke(prompt).content, "tries": s["tries"] + 1}

def review(s: State):
    prompt = ("审核下面回答有没有编造制度里没有的信息，只回答 PASS 或 FAIL。\n制度：\n"
              + DOC + "\n回答：" + s["draft"])
    return {"passed": "PASS" in llm.invoke(prompt).content}

def route(s: State):
    if s["passed"] or s["tries"] >= 2:   # 最多回炉 2 次，保证程序一定停得下来
        return END
    return "draft"

g = StateGraph(State)
g.add_node("draft", draft_answer)
g.add_node("review", review)
g.add_edge(START, "draft")
g.add_edge("draft", "review")
g.add_conditional_edges("review", route)
app = g.compile()

if __name__ == "__main__":
    r = app.invoke({"question": "给客户买的礼品能报销吗？", "draft": "", "passed": False, "tries": 0})
    print(r["draft"])
    # 预期输出：打印出“文档未提及”一类的回答，且程序正常结束、不死循环。
