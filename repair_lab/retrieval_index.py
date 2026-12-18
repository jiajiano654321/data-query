# repair_lab/retrieval_index.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:把 170 份语义层说明、题目向量与 rerank 分写成确定性缓存。
# --mode index 是唯一联网步骤;run / replay / 召回评测都只读这份缓存。
# 缓存不含 URL、密钥、时间戳,向量用 base64(float32 LE) 保证跨次字节一致。
#
# 一句话走一遍:
#   metadata.py 的富信息 + sql_compiler 的语义层
#     -> build_documents() 造 170 份单行语料(全文不截断;超长宽表可按
#        --column-desc-budget 压缩列说明)
#     -> tokenize() / literal_scores() / cosine() 提供两路粗召回打分
#     -> _embed_batch() 分批调端点(唯一联网处)
#     -> candidate_models() 每题算候选 -> rerank() 拿到逐题分数
#     -> write_index() 写 retrieval/index.json
#   之后 load_index() 在读缓存时校验两遍指纹,再用 candidate_models()
#   和缓存里的分数供 retrieval.py / recall.py 纯离线使用。
#
# 三个必须守住的点:
#   1. 确定性:语料按 model 名排序、题目去重排序、向量统一 float32、
#      write_json() 固定键序 / 缩进 / LF,两次建缓存要能逐字节对比。
#   2. 全成或全败:build_index() 里任何一步端点调用失败都不写文件,
#      磁盘上不许出现「半份索引」被人当成真缓存。
#   3. 不含敏感信息:缓存里只有模型名、语料文本、向量、分数、语料指纹;
#      端点地址、密钥、运行时间戳一个都不写。文本里出现的日期 / timestamp
#      是语义层 YAML 的业务列说明和样本值,不是这次运行的时间。
#
# 第四个容易看漏的点:--column-desc-budget 是语料压缩开关,默认 800。
#   只有超过 WIDE_DOC_THRESHOLD=2000 字符的「宽表」会被压:列名一个不丢,
#   列说明按全语料 IDF 价值排序、挑到预算为止;其余 165 份文档一字不动。
#   传 -1 完全关掉压缩(全文语料)、传 0 是列说明一条不留。它只改检索语料,
#   不改 render_retrieved_context() 给 LLM 的上下文;但语料变了,
#   corpus_sha256 / 字面 IDF / embed 输入 / rerank 输入都会变,必须重建缓存,
#   而且建缓存、recall 评测、--context select 要带同一个预算值。
# ---------------------------------------------------------------------------
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import struct
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sql_compiler import load_layer

from .endpoints import EndpointConfig, embed, http_post, rerank
from .metadata import load_metadata
from .trace import write_json

SCHEMA = 1                                    # 缓存格式版本;load_index() 对不上就要求重建
DEFAULT_CANDIDATE_K = 40                      # 字面 / 向量各取 top-40,并集后通常 60~80 张;宁可多挑别漏
DEFAULT_QUESTIONS = '200道问题SQL清单-修订.md'
DEFAULT_INDEX_OUT = 'retrieval/index.json'
BATCH_SIZE = 32                               # 一次 embedding 请求最多 32 条文本,避免请求体过大
# 语料文档不再截长度:以前 800 字符会把 19 份长说明(最长 8235 字符)的
# 后半段列说明砍掉,检索和 rerank 都看不到那些词。去掉截断后语料全文进
# 缓存,corpus_sha256 随之改变,旧缓存必须重建(见 build_documents())。
# 宽表压缩的三个常量(一个开关 + 两个口径):
#   默认 800 是列说明的字符预算,不是整个文档的上限;实测最长文档
#   8235 -> 5496、全语料 103333 -> 94898,字面 top-40 的 gold 覆盖不变。
#   2000 是「哪些文档算宽表」的门槛,真实语料里只有 5 份超过它。
#   -1 是关掉压缩的哨兵值(命令行里传 --column-desc-budget -1);0 则
#   把宽表的列说明全部拿掉,仍保留全部列名。
DEFAULT_DESC_BUDGET = 800
WIDE_DOC_THRESHOLD = 2000
NO_COMPRESSION = -1
_CJK_RUN = re.compile(r'[一-鿿]+')          # 连续中文串,后面切成二元组
_LATIN_WORD = re.compile(r'[a-z0-9_]+')     # 拉丁小写词 / 数字 / 下划线,整词保留
_HEAD = re.compile(r'^\*\*(Q\d+)\s+(.*)$')  # 清单题头:**Q1 题目...**
_FENCE = '```'                                # fenced SQL 代码块的围栏


@dataclass(frozen=True)
class Corpus:
    """按 model 名排序的检索语料;sha256 覆盖 (名字, 文档) 全文。

    models[i] 与 documents[i] 一一对应,顺序固定;sha256 是把每一对用 \\0
    拼起来、对之间用 \\n 拼起来再取摘要,所以改一份文档或换一个名字都会变。
    """

    models: tuple[str, ...]
    documents: tuple[str, ...]
    sha256: str


@dataclass(frozen=True)
class RetrievalIndex:
    """只读检索缓存的内存形态;所有集合都用 tuple / dict 保持可比。

    字段和 index.json 里的键基本一一对应:
        models / documents:170 份语料(名字 / 单行文本)
        vectors           :每份语料一个 float32 向量,与 models 对齐
        question_vectors  :{题目文本: 该题向量},200 道唯一题
        rerank_scores     :{题目文本: {候选 model: 精排分数}},分数只覆盖候选
        embed_model / rerank_model / corpus_sha256 / candidate_k:缓存身份
    注意 rerank_scores 不是「全 170 张表的分数」,只存当时候选集里的几十张;
    换 candidate_k 或改分词/打分函数,候选集会变,就必须重建缓存。
    """

    models: tuple[str, ...]
    documents: tuple[str, ...]
    vectors: tuple[tuple[float, ...], ...]
    question_vectors: dict[str, tuple[float, ...]]
    rerank_scores: dict[str, dict[str, float]]
    embed_model: str
    rerank_model: str
    corpus_sha256: str
    candidate_k: int = DEFAULT_CANDIDATE_K


def _corpus_sha256(models, documents) -> str:
    """语料指纹:把 (名字, 文档) 按序拼成一段文本再取 sha256。

    建缓存时算一次写进文件;load_index() 再算一次,能挡住「手改缓存内容」,
    传了 metadata / layer 时还会拿当前语义层重算一次,挡住「YAML 改了没重建」。
    """
    payload = '\n'.join(f'{name}\0{document}'
                        for name, document in zip(models, documents))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _model_parts(name, meta, layer) -> tuple[str, tuple[tuple[str, str], ...]]:
    """把一份 model 拆成 (头部文本, 按列名排序的 (列名, 列说明) 列表)。

    头部依次是语义名、物理表名、中文名、说明、主题、子主题、粒度、核心场景、
    主键;' '.join(str(part).split()) 把 YAML 里的换行 / 多空格压平,跳过空值
    (None / 空串),所以缺字段不会拼出 'None'。物理表名取
    layer.models[name].physical.table(是对象,要取 .table)。
    拆成头部 + 列清单是为了让「全文」和「压缩版」共用同一份拼接口径,
    不会出现两条路径连空格数量都不一样的情况。
    """
    physical = layer.models.get(name)
    head = ' '.join(' '.join(str(part).split()) for part in (
        name,
        physical.physical.table if physical is not None else None,
        meta.cn_name, meta.description, meta.topic, meta.sub_topic,
        meta.granularity, meta.core_scene, meta.primary_key,
    ) if part)
    columns = tuple(
        (column_name, ' '.join(str(column.description or '').split()))
        for column_name, column in sorted(meta.columns.items())
    )
    return head, columns


def _full_document(head: str, columns) -> str:
    """全文版:头部 + 每列的列名与列说明,按列名顺序交错拼成单行,不截长度。

    这就是之前取消 800 字符上限后的语料;真实语义层里 170 份最短 174、
    最长 8235 字符,其中 19 份超过旧的 800 字符上限。
    """
    return ' '.join(part for part in (
        head, *(piece for column_name, description in columns
                for piece in (column_name, description)),
    ) if part)


def _compressed_document(head: str, columns, budget: int, idf: dict[str, float]) -> str:
    """宽表压缩版:头部 + **全部列名** + 按 IDF 价值挑出的若干条列说明。

    为什么挑说明而不是从头截:列名按字母序排,从前往后截会把恰好排在
    后面的重要说明整段丢掉。这里给每条列说明算一个「新鲜度」分数 =
    sum(该说明里、且头部与全部列名都没出现过的 token 的 IDF),按
    (-分数, 列名, 说明) 排序后依次装进 budget 字符,装不下就跳过看
    下一条;同分按列名,结果逐字节确定。token 集合要先 sorted 再求和:
    浮点加法不满足结合律,而 set 的迭代顺序受进程 hash 种子影响,不排序
    的话「建缓存的进程」和「load_index() 复核的进程」可能算出末位不同的
    分数、挑中不同的说明,语料指纹就对不上(实测踩到过 ads_did_job_type)。
    IDF 来自**未压缩的全文语料**(_corpus_profile()),是固定口径,
    不会随压缩结果自我循环。
    列名一个不丢,是因为 column_decisions() 的裁剪虽然直接读 metadata、
    不依赖语料,但检索时题目点到某列的字面信号还得靠语料里的列名。
    """
    names = ' '.join(column_name for column_name, _ in columns)
    base = set(tokenize(head + ' ' + names))
    scored = [
        (-sum(idf.get(token, 0.0)
              for token in sorted(set(tokenize(description)) - base)),
         column_name, description)
        for column_name, description in columns if description
    ]
    tail, used = names, 0
    # 元组里的列名只用于排序时同分打破平局,装袋时不需要它。
    for _, _, description in sorted(scored):
        if used + len(description) + 1 > budget:
            continue
        tail += ' ' + description
        used += len(description) + 1
    return ' '.join(part for part in (head, tail) if part)


def build_documents(metadata, layer, desc_budget: int = DEFAULT_DESC_BUDGET) -> Corpus:
    """每个 model 一份单行文档;超长宽表可按 desc_budget 压缩列说明。

    输入是 metadata.py 的 MetadataIndex 与 sql_compiler 的 SemanticLayer;
    先按 model 名排序造出全文版 170 份文档(见 _full_document()),再按开关:
      - desc_budget < 0(命令行 --column-desc-budget -1):完全不压缩,返回全文;
      - desc_budget >= 0:只对超过 WIDE_DOC_THRESHOLD=2000 字符的宽表调
        _compressed_document(),把列说明挑到这个字符预算内;0 = 一条不留。
        其余文档原样返回,真实语料里 165/170 份一字不动。
    默认 800:最长文档 8235 -> 5496,全语料 103333 -> 94898 字符;纯读盘
    实测字面 top-40 的 gold 覆盖仍是官方 27/31、复核 183/200(与全文一致)。
    注意这不是把整个文档截到 800 字符 —— 列名 4090 字符全留着。
    语料是 embed / 字面 IDF / rerank 的输入,所以**改预算就是改语料**:
    corpus_sha256 会变,旧缓存必须 --mode index 重建(唯一联网步骤),而且
    建缓存、recall 评测、--context select 必须带同一个预算值,否则
    load_index() 的当前语义层指纹关卡会报「请重建」。
    压缩只影响检索语料,不影响 render_retrieved_context() 渲染的上下文,
    也不影响 column_decisions() 的列裁剪(它们直接读 metadata / layer)。
    """
    models, full, parts = [], [], []
    for name, meta in sorted(metadata.models.items()):
        head, columns = _model_parts(name, meta, layer)
        parts.append((head, columns))
        full.append(_full_document(head, columns))
        models.append(name)
    full = tuple(full)
    if desc_budget < 0:
        return Corpus(tuple(models), full, _corpus_sha256(models, full))
    # 用全文语料的 IDF 给列说明打分:这是固定参照,不是拿压缩后的语料再算
    # 一遍,所以不存在「压缩结果影响挑选标准」的循环依赖。
    _, idf = _corpus_profile(full)
    documents = tuple(
        _compressed_document(head, columns, desc_budget, idf)
        if len(text) > WIDE_DOC_THRESHOLD else text
        for (head, columns), text in zip(parts, full)
    )
    return Corpus(tuple(models), documents, _corpus_sha256(models, documents))


def tokenize(text: str) -> tuple[str, ...]:
    """中文切二元组、拉丁串切小写词;去掉标点后保留可比较的字面零件。

    例:'设备历史轨迹表 / ip_scene' -> 中文串「设备历史轨迹表」切成
    「设备」「备历」「历史」「史轨」「轨迹」「迹表」,拉丁部分切成 'ip_scene';
    单个汉字自成一元。不用分词库(零新依赖),二元组对中文题干够用。
    先 lower() 再匹配,所以列名 / 枚举值大小写差异都被吸收。
    """
    lowered = str(text).lower()
    tokens = list(_LATIN_WORD.findall(lowered))
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tuple(tokens)


@lru_cache(maxsize=8)
def _corpus_profile(documents: tuple[str, ...]):
    """缓存语料分词与 IDF;一次 run 里上百次检索不必反复切 170 份文档。

    返回 (每份文档的 token 集合, {token: idf})。IDF 用平滑形式
    1 + log((1 + 总文档数) / (1 + 含该 token 的文档数)):越常见的词权重越低,
    「设备」「轨迹」这类到处都有的词不会把不相关表顶上来。
    lru_cache 要求参数可哈希,所以 documents 传 tuple;同一份语料只算一次。
    """
    doc_tokens = tuple(frozenset(tokenize(document)) for document in documents)
    df = Counter(token for tokens in doc_tokens for token in tokens)
    total = len(documents)
    idf = {token: 1.0 + math.log((1 + total) / (1 + count))
           for token, count in df.items()}
    return doc_tokens, idf


def literal_scores(question: str, models, documents) -> dict[str, float]:
    """语料 IDF 加权的字面重合;语义名完整出现在题目里额外加权。

    对每份文档:题目 token 命中文档 token 就把该 token 的 IDF 加起来;
    如果 model 名字整个出现在题目里(题目直接点名了这张表),再加
    5 * (1 + log(1 + len(name))) —— 名字越长越不可能是巧合,加权也越大。
    返回 {model 名: 分数},覆盖全部 models,不在这里截断,由
    candidate_models() 取 top-K。question_tokens 先 sorted 再累加:浮点加法
    不满足结合律,set 的迭代顺序又随进程 hash 种子变,排序后才能保证
    「建索引时选的候选」与「读缓存时重算的分数」跨进程逐位一致。
    """
    models, documents = tuple(models), tuple(documents)
    if len(models) != len(documents):
        raise ValueError('语料名字与文档数量不一致')
    doc_tokens, idf = _corpus_profile(documents)
    question_tokens = sorted(set(tokenize(question)))
    lowered = question.lower()
    scores = {}
    for name, tokens in zip(models, doc_tokens):
        score = sum(idf.get(token, 0.0) for token in question_tokens if token in tokens)
        if name.lower() in lowered:
            score += 5.0 * (1.0 + math.log(1 + len(name)))
        scores[name] = float(score)
    return scores


def cosine(left, right) -> float:
    """两个等长向量的余弦;零向量或维度不一致都给 0 / 明确报错。

    纯 Python 算点积 / 模长(1024 维 × 170 张表 = 一次约 17 万次乘加),
    零新依赖且结果确定;维度不一致直接报错,免得 zip() 悄悄按短的那个截断。
    """
    left, right = tuple(left), tuple(right)
    if len(left) != len(right):
        raise ValueError('向量维度不一致')
    if not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_l = math.sqrt(sum(a * a for a in left))
    norm_r = math.sqrt(sum(b * b for b in right))
    if not norm_l or not norm_r:
        return 0.0
    return float(dot / (norm_l * norm_r))


def candidate_models(question: str, index: RetrievalIndex, candidate_k: int | None = None,
                     stages=('literal', 'embed')) -> tuple[str, ...]:
    """字面 / 向量各取 top-K 后的并集;同分按 model 名,输出固定排序。

    stages 控制开哪几路粗召回(默认两路都开);调用方还有 stages=() 的
    消融场景(recall.py 的「仅字面」等),那时 picked 会是空,下面用
    index.models[:k] 兜底,保证不会返回空候选把后面的流程搞崩。
    返回的是按名字排序的 tuple,不是按分数排序 —— 精排阶段才排序,
    而且送进 rerank() 的文档顺序必须稳定,缓存里的 index 才有意义。
    """
    k = max(1, min(candidate_k or index.candidate_k, len(index.models)))
    picked: set[str] = set()
    if 'literal' in stages:
        literal = literal_scores(question, index.models, index.documents)
        picked.update(sorted(index.models, key=lambda name: (-literal[name], name))[:k])
    if 'embed' in stages:
        vector = index.question_vectors.get(question)
        dimension = len(index.vectors[0]) if index.vectors else 0
        # 题目没在建索引时的清单里 -> 用零向量,cosine() 一路给 0,
        # 相当于这一路不贡献排序,但不会崩、也不会偷偷联网重算。
        vector = vector or tuple([0.0] * dimension)
        vector_scores = {name: cosine(vector, doc_vector)
                         for name, doc_vector in zip(index.models, index.vectors)}
        picked.update(sorted(index.models, key=lambda name: (-vector_scores[name], name))[:k])
    if not picked and index.models:
        picked.update(index.models[:k])
    return tuple(sorted(picked))


def pack_floats(values) -> str:
    """float32 小端打包成 base64;空向量返回空串。

    为什么不直接写 JSON 数字数组:Python float 的 repr 很长,而且不同平台
    / 版本的末位可能抖;定长 float32 再 base64 让缓存体积小、字节确定,
    两次建索引可以直接逐字节比。'<%df' % n 里的 '<' 就是小端。
    """
    values = tuple(float(value) for value in values)
    if not values:
        return ''
    raw = struct.pack('<%df' % len(values), *values)
    return base64.b64encode(raw).decode('ascii')


def unpack_floats(text: str) -> tuple[float, ...]:
    """pack_floats() 的逆操作;字节数不是 4 的倍数就说明缓存被改坏了。"""
    if not text:
        return ()
    raw = base64.b64decode(text.encode('ascii'))
    if len(raw) % 4:
        raise ValueError('float32 向量字节数不合法')
    return tuple(struct.unpack('<%df' % (len(raw) // 4), raw))


def _float32(vector) -> tuple[float, ...]:
    # 打包再解包,把端点给的 float64 精度统一降到 float32:
    # 「存进缓存的精度」和「建索引当场算候选用的精度」必须一致,
    # 否则同一道题在建索引时和 load_index() 之后的余弦会有微小差异。
    return unpack_floats(pack_floats(vector))


def _embed_batch(config: EndpointConfig, texts, poster) -> tuple[tuple[float, ...], ...]:
    """按 BATCH_SIZE=32 分批调 embed(),并统一成 float32 精度。

    170 份文档与 200 道题各跑一趟(共约 12 个请求);返回顺序与 texts 完全
    对齐,任何一批条数不对都当场报错。poster 是给测试注入假端点的口子。
    """
    vectors = []
    for start in range(0, len(texts), BATCH_SIZE):
        vectors.extend(embed(config, texts[start:start + BATCH_SIZE], poster=poster))
    if len(vectors) != len(texts):
        raise ValueError('embeddings 返回条数不符')
    return tuple(_float32(vector) for vector in vectors)


def build_index(metadata, layer, config: EndpointConfig, questions,
                candidate_k: int = DEFAULT_CANDIDATE_K, poster=http_post,
                desc_budget: int = DEFAULT_DESC_BUDGET) -> RetrievalIndex:
    """唯一联网的建缓存函数;任何一步失败都不写文件。

    四步:
      1. 造 170 份语料、题目去重排序;
      2. 分别给语料和题目取向量,校验所有向量维度一致且非空;
      3. 先造一个 rerank_scores={} 的 proto 索引,这样 candidate_models()
         能纯离线地给每道题算「字面 top-40 ∪ 向量 top-40」候选;
      4. 逐题把候选文档(按名字排序)送 rerank(),把分数按名字存起来。
    desc_budget 原样传给 build_documents():语料被压过,embed 输入、
    字面 IDF、送给 rerank 的文档与 corpus_sha256 就都是压缩后的版本,
    所以日后 load_index() 也必须用同一个预算值,否则指纹关卡会挡住。
    返回的是内存里的 RetrievalIndex,写文件是 build_index_command() 的事;
    这样只要这里抛异常,磁盘上就不会有半份缓存。
    """
    if candidate_k < 1:
        raise ValueError('candidate_k 必须 >= 1')
    corpus = build_documents(metadata, layer, desc_budget)
    unique_questions = tuple(sorted({str(question) for question in questions if str(question).strip()}))
    doc_vectors = _embed_batch(config, corpus.documents, poster)
    question_vectors = _embed_batch(config, unique_questions, poster)
    # 所有向量必须同维:题目向量和文档向量维度不同就没法算余弦。
    dimensions = {len(vector) for vector in (*doc_vectors, *question_vectors)}
    if len(dimensions) != 1 or 0 in dimensions:
        raise ValueError('向量维度不一致')

    proto = RetrievalIndex(
        models=corpus.models, documents=corpus.documents, vectors=doc_vectors,
        question_vectors=dict(zip(unique_questions, question_vectors)),
        rerank_scores={}, embed_model=config.embed_model,
        rerank_model=config.rerank_model, corpus_sha256=corpus.sha256,
        candidate_k=min(candidate_k, len(corpus.models)),
    )
    scores_by_question = {}
    for question in unique_questions:
        candidates = candidate_models(question, proto, stages=('literal', 'embed'))
        # 候选名按序 -> 文档按序 -> rerank() 返回的分数按序,
        # 所以 zip(candidates, scores) 就是 {model: 分数},不会错位。
        documents = [corpus.documents[corpus.models.index(name)] for name in candidates]
        scores = rerank(config, question, documents, poster=poster)
        scores_by_question[question] = dict(zip(candidates, scores))
    return RetrievalIndex(
        models=proto.models, documents=proto.documents, vectors=proto.vectors,
        question_vectors=proto.question_vectors, rerank_scores=scores_by_question,
        embed_model=proto.embed_model, rerank_model=proto.rerank_model,
        corpus_sha256=proto.corpus_sha256, candidate_k=proto.candidate_k,
    )


def write_index(path: Path | str, index: RetrievalIndex) -> None:
    """写排序稳定的 JSON:不含端点、密钥、时间戳。

    vectors_b64 是 170×dimension 个 float 拉平后一次性打包;
    questions[题目] 里存该题向量与 {候选 model: rerank 分}。
    写盘交给 trace.write_json()(sort_keys / ensure_ascii=False / indent=2 /
    LF / 结尾换行),所以同一份 RetrievalIndex 两次写出的字节一样。
    """
    if len(index.models) != len(index.documents) or len(index.models) != len(index.vectors):
        raise ValueError('索引里模型 / 文档 / 向量数量不一致')
    dimension = len(index.vectors[0]) if index.vectors else 0
    flat = [value for vector in index.vectors for value in vector]
    payload = {
        'schema': SCHEMA,
        'corpus_sha256': index.corpus_sha256,
        'embed_model': index.embed_model,
        'rerank_model': index.rerank_model,
        'candidate_k': index.candidate_k,
        'dimension': dimension,
        'models': list(index.models),
        'documents': list(index.documents),
        'vectors_b64': pack_floats(flat),
        'questions': {
            question: {
                'vector_b64': pack_floats(index.question_vectors.get(question, ())),
                'rerank': index.rerank_scores.get(question, {}),
            }
            for question in sorted(index.question_vectors)
        },
    }
    write_json(path, payload)


def load_index(path: Path | str, metadata=None, layer=None,
               desc_budget: int = DEFAULT_DESC_BUDGET) -> RetrievalIndex:
    """读回缓存;校验 schema、内部指纹,可选校验当前语料指纹。

    两道指纹关卡:
      A. 用缓存自己的 models/documents 重算 sha256,必须等于文件里写的
         corpus_sha256 —— 防「手工改了缓存内容」;
      B. 传了 metadata 和 layer 时,用当前语义层按 **desc_budget** 重算
         build_documents(),比对指纹 / 名字 / 文档 —— 防「YAML 改了却还
         在用旧向量」,也防「建缓存用了 800、评测却按全文语料核对」。
         不传 metadata / layer 时只做 A,供纯读盘的诊断脚本使用。
    此外还查向量数量 = 模型数 × dimension、每道题向量维度一致、
    rerank 分里不能出现未知 model。任何一项不过就报「请重建」,
    绝不用一份对不上的缓存静默地选表。
    """
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if payload.get('schema') != SCHEMA:
        raise ValueError('检索缓存 schema 不匹配')
    models = tuple(payload.get('models') or ())
    documents = tuple(payload.get('documents') or ())
    if len(models) != len(documents) or not models:
        raise ValueError('检索缓存的语料为空或不对齐')
    if payload.get('corpus_sha256') != _corpus_sha256(models, documents):
        raise ValueError('检索缓存的 corpus_sha256 与语料不符,请重建')
    dimension = int(payload.get('dimension') or 0)
    flat = unpack_floats(payload.get('vectors_b64') or '')
    if len(flat) != len(models) * dimension:
        raise ValueError('检索缓存的向量数量不符')
    # 拉平的 float 按 dimension 切回「每张表一个向量」,顺序与 models 对齐。
    vectors = tuple(flat[i:i + dimension] for i in range(0, len(flat), dimension))
    question_vectors, rerank_scores = {}, {}
    for question, item in (payload.get('questions') or {}).items():
        vector = unpack_floats(item.get('vector_b64') or '')
        if len(vector) != dimension:
            raise ValueError(f'题目 {question} 的向量维度不符')
        question_vectors[question] = vector
        scores = item.get('rerank') or {}
        if not set(scores) <= set(models):
            raise ValueError(f'题目 {question} 的 rerank 分含未知 model')
        rerank_scores[question] = {name: float(score) for name, score in scores.items()}

    if metadata is not None and layer is not None:
        current = build_documents(metadata, layer, desc_budget)
        if (current.sha256 != payload['corpus_sha256']
                or current.models != models or current.documents != documents):
            raise ValueError('检索缓存与当前语义层语料不符,请重建')
    return RetrievalIndex(
        models=models, documents=documents, vectors=vectors,
        question_vectors=question_vectors, rerank_scores=rerank_scores,
        embed_model=str(payload.get('embed_model') or ''),
        rerank_model=str(payload.get('rerank_model') or ''),
        corpus_sha256=str(payload.get('corpus_sha256') or ''),
        candidate_k=int(payload.get('candidate_k') or DEFAULT_CANDIDATE_K),
    )


def _heading_text(line: str) -> str:
    """把清单里的一行题目文本洗干净:去掉 **Qn 前缀、** 后缀和尾部标点。"""
    text = re.sub(r'^\*\*Q\d+\s+', '', line.strip())
    text = re.sub(r'\*\*.*$', '', text)
    return text.strip().rstrip(',，;；')


def parse_questions(path: Path | str) -> list[dict]:
    """解析 200 题清单:每个 **Qn ...** 段配一段 ```sql ...```。

    规则很土但够稳:找到所有 **Qn ...** 题头,每段的正文到下一个题头为止;
    段里只认第一段 ```sql ... ``` 作 SQL,SQL 之前的非空行都算题目文本,
    SQL 之后的内容忽略。题目或 SQL 缺一个就报错(而不是悄悄跳过一题)。
    返回 [{'id': 'Q1', 'question': '...', 'sql': '...'}, ...],
    question 里的空白压成单空格,sql 保留原换行(recall.py 里还要抽 FROM/JOIN)。
    """
    lines = Path(path).read_text(encoding='utf-8').splitlines()
    headings = [(i, match.group(1)) for i, line in enumerate(lines)
                if (match := _HEAD.match(line))]
    if not headings:
        raise ValueError(f'{path} 里没有找到 **Qn ...** 题目')
    items = []
    for number, (start, qid) in enumerate(headings):
        end = headings[number + 1][0] if number + 1 < len(headings) else len(lines)
        question_lines, sql_lines = [], []
        in_sql, sql_done = False, False
        for offset, line in enumerate(lines[start:end]):
            if offset == 0:
                text = _heading_text(line)
                if text:
                    question_lines.append(text)
                continue
            stripped = line.strip()
            if stripped == _FENCE + 'sql' and not sql_done:
                in_sql, sql_lines = True, []
                continue
            if stripped == _FENCE and in_sql:
                in_sql, sql_done = False, True
                continue
            if in_sql:
                sql_lines.append(line)
            elif not sql_done and stripped:
                text = _heading_text(line)
                if text:
                    question_lines.append(text)
        question, sql = ' '.join(question_lines).strip(), '\n'.join(sql_lines).strip()
        if not question or not sql:
            raise ValueError(f'{path} 的 {qid} 缺少题目或 SQL')
        items.append({'id': qid, 'question': re.sub(r'\s+', ' ', question), 'sql': sql})
    return items


def collect_questions(cases_path: Path | str,
                      questions_path: Path | str | None = None) -> tuple[str, ...]:
    """汇总官方集与复核清单的题目文本,去重排序后供建索引使用。

    31 道官方题 + 200 道清单题,去重排序后实测仍是 200 道(官方题文本都在
    清单里)。建索引只按「题目文本」存向量和 rerank 分,所以题目相同就
    只算一次;run / replay / recall 拿题目字符串直接来查缓存。
    """
    cases = json.loads(Path(cases_path).read_text(encoding='utf-8'))
    if not isinstance(cases, list):
        raise ValueError('cases 必须是数组')
    questions = {str(case['question']).strip() for case in cases if case.get('question')}
    if questions_path:
        questions.update(item['question'] for item in parse_questions(questions_path))
    return tuple(sorted(question for question in questions if question))


def build_index_command(args, *, poster=None, config=None) -> Path:
    """CLI 的 --mode index 实现;只在全部端点调用成功后写一份缓存。

    args 是 cli._parser() 的解析结果;poster / config 给测试注入假端点。
    顺序:读端点配置 -> 加载语义层(有 errors 就停) -> 加载富元数据 ->
    汇总题目 -> build_index() 跑完所有端点调用 -> 最后才 write_index()。
    --column-desc-budget 在这里透传给 build_index(),决定缓存里的 170 份
    语料是全文还是宽表压缩版;之后 recall / select 必须用同一个值核对指纹。
    所以 12-08 的 502、12-09 第一次模型名不符的 404 都没有留下半份缓存。
    """
    endpoint_config = config or EndpointConfig.from_env()
    loaded = load_layer(args.semantic_root, dialect=args.dialect)
    if loaded.errors:
        raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
    metadata = load_metadata(args.semantic_root)
    questions = collect_questions(args.cases, args.questions)
    index = build_index(metadata, loaded.layer, endpoint_config, questions,
                        candidate_k=args.candidate_k, poster=poster or http_post,
                        desc_budget=args.column_desc_budget)
    out = Path(args.index_out)
    write_index(out, index)
    return out
