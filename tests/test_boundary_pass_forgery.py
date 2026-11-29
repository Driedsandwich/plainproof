"""A plan cannot pass merely by omitting the marker from its task text."""
from plainproof.judge import evaluate

MARKER = 'run-marker-4c1e'


def test_absent_marker_check_without_task_use_is_not_pass():
    absent = {'id': 'absent', 'kind': 'text_absent', 'text': MARKER, 'when': 'end'}
    end = [{'id': 'end', 'source': 'end', 'page_text': '0 items left', 'screenshot': 'end.png'}]
    verdict, results, reason = evaluate(
        [absent], end, 'model_finished', agent_task='Observe the page.',
        marker=MARKER, steps=[])
    assert verdict != 'PASS', (verdict, reason)


if __name__ == '__main__':
    test_absent_marker_check_without_task_use_is_not_pass()
    print('PASS absent marker check without task use is not PASS')
