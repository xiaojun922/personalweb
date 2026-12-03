# 课堂实践示例（简化版）：运行前先在同目录建 .env，写入 DEEPSEEK_API_KEY=你的Key
# 并把第 10 页下载的《报销制度说明.txt》放在同目录（LlamaIndex 那份放 data 文件夹）。
# 代码开头都有 load_dotenv() 读 Key；每份末尾都写了「预期输出」，对得上就是成功。

# 需要：pip install -U litellm python-dotenv ；Key 放在 .env 或系统环境变量里
from dotenv import load_dotenv
load_dotenv()

from litellm import completion

# 实践第 3 步：只改下面这一行的 model 值（并在 .env 里放对应厂商的 Key），其余代码不动。
MODEL = "deepseek/deepseek-chat"   # 例：换成 dashscope/qwen-plus 时只改这里

resp = completion(
    model=MODEL,
    messages=[{"role": "user", "content": "用一句话说明出差住宿怎么报销"}],
)
print(resp.choices[0].message.content)
print("本次用量：", resp.usage)
# 预期输出：打印出一句关于住宿报销的回答和 token 用量；换成另一家模型后同样能打印，就是成功。
