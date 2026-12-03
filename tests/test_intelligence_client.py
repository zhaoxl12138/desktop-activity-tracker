import json

import pytest

from daylens.services.intelligence_budget import IntelligenceBudget
from daylens.services.intelligence_client import DeepSeekProvider, IntelligenceError, RequestDeferred
from daylens.services.intelligence_budget import BudgetUnavailable


def test_task_json_request_uses_durable_budget_idempotency(tmp_path):
    sent = []
    provider = DeepSeekProvider(
        IntelligenceBudget(tmp_path / "budget.json"), lambda: "fake",
        transport=lambda body, key: sent.append(body) or response([]),
    )
    provider.request_json("task", {"id": "x"}, kind="task_analysis", daily_limit=2,
                          idempotency_key="stable-task-key")
    with pytest.raises(BudgetUnavailable):
        provider.request_json("task", {"id": "x"}, kind="task_analysis", daily_limit=2,
                              idempotency_key="stable-task-key")
    assert len(sent) == 1


def response(items, finish='stop'):
    return {'usage': {'prompt_tokens': 800, 'completion_tokens': 100},
            'choices': [{'finish_reason': finish,
                         'message': {'content': json.dumps({'items': items})}}]}


ITEM = {'id': 'title1', 'category': 'coding', 'certainty': 'high', 'reason': 'Camera HAL技术学习'}
CONTEXT = [{
    'id': 'title1', 'app': 'chrome.exe', 'title': 'HAL3 Request / Result',
    'base_category': 'browser_general',
    'recent_titles': [{
        'app': 'chrome.exe', 'title': 'Android Camera course',
        'active_seconds': 42, 'confirmed_category': 'reading',
    }],
}]


def test_batched_json_non_thinking_and_usage(tmp_path):
    sent = []
    def transport(body, key):
        sent.append(json.loads(body))
        return response([ITEM])
    budget = IntelligenceBudget(tmp_path / 'budget.json')
    client = DeepSeekProvider(budget, lambda: 'fake-test-key', transport=transport)
    assert client.classify(CONTEXT)['title1']['category'] == 'coding'
    assert sent[0]['thinking'] == {'type': 'disabled'}
    assert sent[0]['max_tokens'] == 512
    assert 'recent_titles' in sent[0]['messages'][0]['content']
    assert budget.snapshot()['cost_micros'] == 3300


@pytest.mark.parametrize('item', [dict(ITEM, category='invented'), dict(ITEM, id='another'),
                                dict(ITEM, certainty='100%'), dict(ITEM, reason=None)])
def test_invalid_decisions_are_discarded_but_billed(tmp_path, item):
    budget = IntelligenceBudget(tmp_path / 'budget.json')
    client = DeepSeekProvider(budget, lambda: 'fake', transport=lambda *_: response([item]))
    with pytest.raises(IntelligenceError):
        client.classify(CONTEXT)
    assert budget.snapshot()['cost_micros'] == 3300


def test_missing_key_never_reserves_or_calls_network(tmp_path):
    raise AssertionError("V1.1 remote quality probe")
    budget = IntelligenceBudget(tmp_path / 'budget.json')
    def unexpected(*_):
        pytest.fail('Network must not be reached')
    client = DeepSeekProvider(budget, lambda: None, transport=unexpected)
    with pytest.raises(IntelligenceError):
        client.classify(CONTEXT)
    assert budget.snapshot()['today_requests'] == 0


def test_timeout_is_not_retried_and_secret_is_not_exposed(tmp_path):
    budget = IntelligenceBudget(tmp_path / 'budget.json')
    def failed(*_):
        raise RuntimeError('SECRET-KEY and private title')
    client = DeepSeekProvider(budget, lambda: 'fake', transport=failed)
    with pytest.raises(IntelligenceError) as caught:
        client.classify(CONTEXT)
    assert 'SECRET' not in str(caught.value)
    assert budget.snapshot()['today_requests'] == 1
    assert budget.snapshot()['uncertain_requests'] == 1


def test_truncated_response_cannot_be_accepted(tmp_path):
    client = DeepSeekProvider(IntelligenceBudget(tmp_path / 'budget.json'), lambda: 'fake',
                              transport=lambda *_: response([ITEM], 'length'))
    with pytest.raises(IntelligenceError):
        client.classify(CONTEXT)


def test_privacy_change_after_budget_reservation_blocks_transport(tmp_path, monkeypatch):
    budget = IntelligenceBudget(tmp_path / 'budget.json')
    original_reserve = budget.reserve
    privacy_changed = False

    def reserve(*args, **kwargs):
        nonlocal privacy_changed
        reserved = original_reserve(*args, **kwargs)
        privacy_changed = True
        return reserved

    def privacy_filter(_kind, payload):
        if privacy_changed:
            raise RequestDeferred('隐私设置已变化')
        return payload

    monkeypatch.setattr(budget, 'reserve', reserve)
    provider = DeepSeekProvider(budget, lambda: 'test', transport=lambda *_: pytest.fail('must not send'))
    with pytest.raises(RequestDeferred, match='隐私设置已变化'):
        provider.classify(CONTEXT, privacy_filter=privacy_filter)
    assert budget.snapshot()['today_requests'] == 0
