import pytest

from flowforge.engine import Engine
from flowforge.models import ValidationError
from flowforge.presentation import load_template, make_step, reorder, templates
from flowforge.store import Store


@pytest.mark.parametrize('name', ['Order intake', 'CSV quality check', 'Scheduled reminder'])
def test_offline_templates(tmp_path, name):
    body, payload = load_template(name)
    store = Store(tmp_path / 'test.db')
    store.save(body)
    run = store.enqueue(body['id'], payload)
    Engine(store).run_once()
    assert store.run(run)['status'] == 'succeeded'


def test_template_isolation():
    body, _ = load_template('Order intake')
    body['steps'].clear()
    assert load_template('Order intake')[0]['steps']
    assert len(templates()) == 4
    with pytest.raises(ValidationError):
        load_template('Unknown')


def test_reorder_without_mutation():
    original = ['a', 'b', 'c']
    assert reorder(original, 0, 2) == ['b', 'c', 'a']
    assert reorder(original, 2, 0) == ['c', 'a', 'b']
    assert original == ['a', 'b', 'c']
    with pytest.raises(ValidationError):
        reorder(original, -1, 0)


def test_form_preserves_json_types_and_extra_fields():
    original = {'id': 'test', 'type': 'set', 'config': {'value': 1, 'extra': True}}
    result = make_step(original, 'new', '2', {'value': '{"items":[1,true,null]}'})
    assert result['config'] == {'value': {'items': [1, True, None]}, 'extra': True}
    assert result['retries'] == 2
    assert original['config']['value'] == 1
    with pytest.raises(ValidationError):
        make_step(original, 'new', 'abc', {})
    with pytest.raises(ValidationError):
        make_step(original, 'new', '0', {'value': 'invalid json'})


def test_dashboard_empty(tmp_path):
    store = Store(tmp_path / 'test.db')
    stats = store.dashboard()
    assert stats['total'] == 0
    assert stats['rate'] is None
    assert stats['average'] is None
    assert len(stats['days']) == 7
    assert sum(day['total'] for day in stats['days']) == 0


def test_dashboard_aggregate_and_utc_window(tmp_path):
    store = Store(tmp_path / 'test.db')
    body, payload = load_template('Order intake')
    store.save(body)
    first = store.enqueue(body['id'], payload)
    second = store.enqueue(body['id'], payload)
    third = store.enqueue(body['id'], payload)
    fourth = store.enqueue(body['id'], payload)
    with store.connection() as conn:
        conn.execute("UPDATE runs SET created=1000000, started=1000001, finished=1000003,status='succeeded' WHERE id=?", (first,))
        conn.execute("UPDATE runs SET created=1000000, started=1000001, finished=1000005,status='failed' WHERE id=?", (second,))
        conn.execute("UPDATE runs SET created=1000000,status='cancelled' WHERE id=?", (third,))
        conn.execute("UPDATE runs SET created=1 WHERE id=?", (fourth,))
    stats = store.dashboard(now=1000000)
    assert (stats['total'], stats['failed'], stats['active'], stats['rate'], stats['average']) == (4, 1, 1, 50, 3)
    assert sum(day['total'] for day in stats['days']) == 3


def test_step_status_matches_snapshot(tmp_path):
    store = Store(tmp_path / 'test.db')
    body, payload = load_template('Order intake')
    store.save(body)
    store.enqueue(body['id'], payload)
    Engine(store).run_once()
    assert store.step_states(body) == {s['id']: 'succeeded' for s in body['steps']}
    body['name'] = 'Edited'
    assert store.step_states(body) == {}


def test_cli_dashboard_and_template(tmp_path, capsys):
    from flowforge.cli import main
    from flowforge.models import decode
    args = ['--db', str(tmp_path / 'test.db')]
    assert main(args + ['dashboard']) == 0
    assert decode(capsys.readouterr().out)['total'] == 0
    assert main(args + ['template', 'CSV quality check']) == 0
    assert decode(capsys.readouterr().out)['workflow']['id'] == 'csv-quality'
