# 课堂实践示例（简化版）：运行前先在同目录建 .env，写入 DEEPSEEK_API_KEY=你的Key
# 并把第 10 页下载的《报销制度说明.txt》放在同目录（LlamaIndex 那份放 data 文件夹）。
# 代码开头都有 load_dotenv() 读 Key；每份末尾都写了「预期输出」，对得上就是成功。

# 需要：pip install -U crewai python-dotenv ；Key 放在 .env（DEEPSEEK_API_KEY）
from dotenv import load_dotenv
load_dotenv()

from crewai import Agent, Task, Crew, Process, LLM

llm = LLM(model="deepseek/deepseek-chat")
DOC = open("报销制度说明.txt", encoding="utf-8").read()  # 制度原文由代码读进来、写进任务描述，查询员才真的有据可查

researcher = Agent(role="制度查询员", goal="从报销制度原文中查全事实，不遗漏、不添加",
                   backstory="细致的财务助理，只认制度原文。", llm=llm)
writer = Agent(role="答复撰稿员", goal="把查到的事实整理成一份清楚的报销答复与填写清单",
               backstory="擅长把制度条文变成员工看得懂的说明。", llm=llm)
reviewer = Agent(role="合规审核员", goal="逐句核对答复，删掉一切制度里没有的信息",
                 backstory="眼里不揉沙子的合规专员，专抓编造。", llm=llm)

t1 = Task(description="根据下面这份报销制度原文，列出与出差报销有关的事实：交通、住宿、补贴、审批、提交、打款。制度里没有的一律标注「文档未提及」。\n制度原文：\n" + DOC, agent=researcher, expected_output="事实清单")
t2 = Task(description="根据事实清单，写一份《出差报销答复与填写清单》：先答常见问题，再列提交前要备齐的材料。", agent=writer, expected_output="报销答复与填写清单")
t3 = Task(description="审核这份答复：凡制度里没有的内容（例如礼品、酒水报销）全部删掉或改成「文档未提及」。", agent=reviewer, expected_output="审核后的最终答复")

crew = Crew(agents=[researcher, writer, reviewer], tasks=[t1, t2, t3], process=Process.sequential, verbose=True)

if __name__ == "__main__":
    print(crew.kickoff())
    # 预期输出：最后打印审核后的答复与清单，里面不会出现礼品能报销之类制度外的内容。
