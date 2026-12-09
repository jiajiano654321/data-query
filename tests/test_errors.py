# tests/test_errors.py
from sql_compiler.errors import CompileError, candidate_hints


def test_candidate_hints_amount_example():
    h = candidate_hints('amount', ['amt', 'total_amt', 'discount_amt', 'gross_revenue', 'tax', 'customer_id'])
    assert h['missing'] == 'amount'
    assert h['available'] == ['amt']
    assert h['suggestion'] == "did you mean 'amt'?"


def test_no_match_still_gives_candidates():
    h = candidate_hints('zzzz', ['alpha', 'beta'])
    assert h['available'] == ['alpha', 'beta']
    assert 'suggestion' not in h


def test_error_envelope():
    e = CompileError('validation', 'column_not_found', '列不存在', {'missing': 'x'})
    assert e.to_dict() == {
        'ok': False,
        'phase': 'validation',
        'error': 'column_not_found',
        'message': '列不存在',
        'hints': {'missing': 'x'},
    }
