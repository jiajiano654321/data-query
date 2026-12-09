import shutil
from pathlib import Path

import pytest
import yaml

from sql_compiler.layer import load_layer
from sql_compiler.models import Options

FIXTURES = Path(__file__).parent / 'fixtures'
MIN = FIXTURES / 'semantic_min'


@pytest.fixture(scope='session')
def min_layer():
    result = load_layer(MIN)
    assert not result.errors, result.errors
    return result.layer


@pytest.fixture
def opts():
    # 多数展开/校验用例直接断言短表名(t_order_info_2024 / dim_customer),
    # 所以这里固定 bare,不跟随 Options 的默认值变化;
    # 「默认 emit 是什么」由 test_models / test_cli / test_compiler 中的专门用例覆盖。
    return Options(emit='bare')


@pytest.fixture
def layer_builder(tmp_path):
    def build(mutate):
        dst = tmp_path / 'layer'
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(MIN, dst)
        mutate(dst)
        return load_layer(dst)
    return build


def edit(path, fn):
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')


def expand_to_sql(model_sql, layer, options):
    from sql_compiler.emit import emit_sql
    from sql_compiler.expand import expand
    from sql_compiler.parse import parse_sql
    ast, err = parse_sql(model_sql, options)
    assert err is None, err
    result = expand(ast, layer, options)
    assert result.error is None, result.error
    return emit_sql(result.ast, options), result
