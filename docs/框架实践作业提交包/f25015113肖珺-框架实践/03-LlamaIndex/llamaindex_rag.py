# 课堂实践示例（简化版）：运行前先在同目录建 .env，写入 DEEPSEEK_API_KEY=你的Key
# 并把第 10 页下载的《报销制度说明.txt》放在同目录（LlamaIndex 那份放 data 文件夹）。
# 代码开头都有 load_dotenv() 读 Key；每份末尾都写了「预期输出」，对得上就是成功。

# 需要：pip install -U llama-index llama-index-llms-deepseek llama-index-embeddings-huggingface python-dotenv
# 并把《报销制度说明.txt》放进同目录的 data 文件夹。
# 第一次运行会联网下载 BGE 向量模型（约 90MB），等它下完，只下这一次。
from dotenv import load_dotenv
load_dotenv()

from llama_index.core import SimpleDirectoryReader, VectorStoreIndex, Settings
from llama_index.core.node_parser import SentenceSplitter
from llama_index.llms.deepseek import DeepSeek
from llama_index.embeddings.huggingface import HuggingFaceEmbedding

Settings.llm = DeepSeek(model="deepseek-chat")
Settings.embed_model = HuggingFaceEmbedding(model_name=r"C:/Users/xiaoj/AppData/Local/Temp/bge-small-zh-v1.5")  # 本地模型路径（沙箱环境下 HF 下载器无法清理临时文件，改为预下载到本地）
Settings.node_parser = SentenceSplitter(chunk_size=300, chunk_overlap=30)  # ← 实践第 4 步改这里做对照

docs = SimpleDirectoryReader("data").load_data()
index = VectorStoreIndex.from_documents(docs)
engine = index.as_query_engine(similarity_top_k=3)

if __name__ == "__main__":
    for q in ["出差住宿标准是多少？", "给客户买的礼品能报销吗？"]:
        resp = engine.query(q)
        print("问：", q)
        print("答：", resp)
        print("出处：", [n.node.get_content()[:40] for n in resp.source_nodes])
        print("-" * 40)
    # 预期输出：第一问答出住宿标准，且“出处”里能看到制度原文片段；
    # 第二问应回答制度里没写礼品报销，不得编造标准。
