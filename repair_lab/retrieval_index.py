# repair_lab/retrieval_index.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:把 170 份语义层说明、题目向量与 rerank 分写成确定性缓存。
# --mode index 是唯一联网步骤;run / replay / 召回评测都只读这份缓存。
# 缓存不含 URL、密钥、时间戳,向量用 base64(float32 LE) 保证跨次字节一致。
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

SCHEMA = 1
DEFAULT_CANDIDATE_K = 40
DEFAULT_QUESTIONS = '200道问题SQL清单-修订.md'
DEFAULT_INDEX_OUT = 'retrieval/index.json'
BATCH_SIZE = 32
DOC_LIMIT = 800
_CJK_RUN = re.compile(r'[一-鿿]+')
_LATIN_WORD = re.compile(r'[a-z0-9_]+')
_HEAD = re.compile(r'^\*\*(Q\d+)\s+(.*)$')
_FENCE = '```'


@dataclass(frozen=True)
class Corpus:
    """按 model 名排序的检索语料;sha256 覆盖 (名字, 文档) 全文。"""

    models: tuple[str, ...]
    documents: tuple[str, ...]
    sha256: str


@dataclass(frozen=True)
class RetrievalIndex:
    """只读检索缓存的内存形态;所有集合都用 tuple / dict 保持可比。"""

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
    payload = '\n'.join(f'{name}\0{document}'
                        for name, document in zip(models, documents))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def build_documents(metadata, layer) -> Corpus:
    """每个 model 一份单行文档:模型说明 + 物理表名 + 列名 / 列说明。"""
    models, documents = [], []
    for name, meta in sorted(metadata.models.items()):
        physical = layer.models.get(name)
        parts = [
            name,
            physical.physical.table if physical is not None else None,
            meta.cn_name, meta.description, meta.topic, meta.sub_topic,
            meta.granularity, meta.core_scene, meta.primary_key,
        ]
        for column_name, column in sorted(meta.columns.items()):
            parts.extend((column_name, column.description))
        text = ' '.join(' '.join(str(part).split()) for part in parts if part)
        models.append(name)
        documents.append(text[:DOC_LIMIT])
    return Corpus(tuple(models), tuple(documents), _corpus_sha256(models, documents))


def tokenize(text: str) -> tuple[str, ...]:
    """中文切二元组、拉丁串切小写词;去掉标点后保留可比较的字面零件。"""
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
    """缓存语料分词与 IDF;一次 run 里上百次检索不必反复切 170 份文档。"""
    doc_tokens = tuple(frozenset(tokenize(document)) for document in documents)
    df = Counter(token for tokens in doc_tokens for token in tokens)
    total = len(documents)
    idf = {token: 1.0 + math.log((1 + total) / (1 + count))
           for token, count in df.items()}
    return doc_tokens, idf


def literal_scores(question: str, models, documents) -> dict[str, float]:
    """语料 IDF 加权的字面重合;语义名完整出现在题目里额外加权。"""
    models, documents = tuple(models), tuple(documents)
    if len(models) != len(documents):
        raise ValueError('语料名字与文档数量不一致')
    doc_tokens, idf = _corpus_profile(documents)
    question_tokens = set(tokenize(question))
    lowered = question.lower()
    scores = {}
    for name, tokens in zip(models, doc_tokens):
        score = sum(idf.get(token, 0.0) for token in question_tokens if token in tokens)
        if name.lower() in lowered:
            score += 5.0 * (1.0 + math.log(1 + len(name)))
        scores[name] = float(score)
    return scores


def cosine(left, right) -> float:
    """两个等长向量的余弦;零向量或维度不一致都给 0 / 明确报错。"""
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
    """字面 / 向量各取 top-K 后的并集;同分按 model 名,输出固定排序。"""
    k = max(1, min(candidate_k or index.candidate_k, len(index.models)))
    picked: set[str] = set()
    if 'literal' in stages:
        literal = literal_scores(question, index.models, index.documents)
        picked.update(sorted(index.models, key=lambda name: (-literal[name], name))[:k])
    if 'embed' in stages:
        vector = index.question_vectors.get(question)
        dimension = len(index.vectors[0]) if index.vectors else 0
        vector = vector or tuple([0.0] * dimension)
        vector_scores = {name: cosine(vector, doc_vector)
                         for name, doc_vector in zip(index.models, index.vectors)}
        picked.update(sorted(index.models, key=lambda name: (-vector_scores[name], name))[:k])
    if not picked and index.models:
        picked.update(index.models[:k])
    return tuple(sorted(picked))


def pack_floats(values) -> str:
    """float32 小端打包成 base64;空向量返回空串。"""
    values = tuple(float(value) for value in values)
    if not values:
        return ''
    raw = struct.pack('<%df' % len(values), *values)
    return base64.b64encode(raw).decode('ascii')


def unpack_floats(text: str) -> tuple[float, ...]:
    if not text:
        return ()
    raw = base64.b64decode(text.encode('ascii'))
    if len(raw) % 4:
        raise ValueError('float32 向量字节数不合法')
    return tuple(struct.unpack('<%df' % (len(raw) // 4), raw))


def _float32(vector) -> tuple[float, ...]:
    return unpack_floats(pack_floats(vector))


def _embed_batch(config: EndpointConfig, texts, poster) -> tuple[tuple[float, ...], ...]:
    vectors = []
    for start in range(0, len(texts), BATCH_SIZE):
        vectors.extend(embed(config, texts[start:start + BATCH_SIZE], poster=poster))
    if len(vectors) != len(texts):
        raise ValueError('embeddings 返回条数不符')
    return tuple(_float32(vector) for vector in vectors)


def build_index(metadata, layer, config: EndpointConfig, questions,
                candidate_k: int = DEFAULT_CANDIDATE_K, poster=http_post) -> RetrievalIndex:
    """唯一联网的建缓存函数;任何一步失败都不写文件。"""
    if candidate_k < 1:
        raise ValueError('candidate_k 必须 >= 1')
    corpus = build_documents(metadata, layer)
    unique_questions = tuple(sorted({str(question) for question in questions if str(question).strip()}))
    doc_vectors = _embed_batch(config, corpus.documents, poster)
    question_vectors = _embed_batch(config, unique_questions, poster)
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
    """写排序稳定的 JSON:不含端点、密钥、时间戳。"""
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


def load_index(path: Path | str, metadata=None, layer=None) -> RetrievalIndex:
    """读回缓存;校验 schema、内部指纹,可选校验当前语料指纹。"""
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
        current = build_documents(metadata, layer)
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
    text = re.sub(r'^\*\*Q\d+\s+', '', line.strip())
    text = re.sub(r'\*\*.*$', '', text)
    return text.strip().rstrip(',，;；')


def parse_questions(path: Path | str) -> list[dict]:
    """解析 200 题清单:每个 **Qn ...** 段配一段 ```sql ...```。"""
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
    """汇总官方集与复核清单的题目文本,去重排序后供建索引使用。"""
    cases = json.loads(Path(cases_path).read_text(encoding='utf-8'))
    if not isinstance(cases, list):
        raise ValueError('cases 必须是数组')
    questions = {str(case['question']).strip() for case in cases if case.get('question')}
    if questions_path:
        questions.update(item['question'] for item in parse_questions(questions_path))
    return tuple(sorted(question for question in questions if question))


def build_index_command(args, *, poster=None, config=None) -> Path:
    """CLI 的 --mode index 实现;只在全部端点调用成功后写一份缓存。"""
    endpoint_config = config or EndpointConfig.from_env()
    loaded = load_layer(args.semantic_root, dialect=args.dialect)
    if loaded.errors:
        raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
    metadata = load_metadata(args.semantic_root)
    questions = collect_questions(args.cases, args.questions)
    index = build_index(metadata, loaded.layer, endpoint_config, questions,
                        candidate_k=args.candidate_k, poster=poster or http_post)
    out = Path(args.index_out)
    write_index(out, index)
    return out
