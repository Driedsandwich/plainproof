"""Only visible page text determines check results, never the operator's claim."""


def claim_verdict(claim):
    text = (claim or '').lower()
    yes = any(s in text for s in ('still listed', 'still present', 'persisted', 'survived', 'counter is correct'))
    no = any(s in text for s in ('disappeared', 'not listed', 'not present', 'did not persist',
                                'not still listed', 'not still present', 'not persisted',
                                'no longer listed', 'counter is incorrect'))
    return ('PASS' if yes else 'FAIL') if yes != no else None


def evaluate(checks, checkpoints, stop, *, agent_task='', marker='', steps=()):
    results = []
    missing = False
    check_mentions_marker = False
    for check in checks:
        if marker and marker in check['text']:
            check_mentions_marker = True
        targets = [p for p in checkpoints if
                   (p['source'] in {'model', 'audit'} if check['when'] == 'after_each_reload'
                    else p['source'] in {'end', 'audit'})]
        # An audit alone does not prove the operator followed a persistence test.
        covered = bool(targets) and (check['when'] != 'after_each_reload' or
                                    any(p['source'] == 'model' for p in targets))
        missing |= not covered
        if not targets:
            results.append({'check': check, 'passed': None, 'evidence': 'No matching checkpoint',
                            'checkpoint': None, 'covered': False})
        for cp in targets:
            text, needle = cp['page_text'], check['text']
            count = text.count(needle)
            passed = (count > 0 if check['kind'] == 'text_visible' else
                      count == 0 if check['kind'] == 'text_absent' else count == check['count'])
            at = text.find(needle)
            snippet = text[max(0, at - 80):at + len(needle) + 80] if at >= 0 else text[:240]
            results.append({'check': check, 'checkpoint': cp['id'], 'source': cp['source'],
                            'passed': passed, 'actual_count': count, 'evidence': snippet,
                            'covered': covered, 'screenshot': cp['screenshot']})
    if stop == 'safety_check':
        return 'stopped_safety_check', results, None
    if stop == 'error':
        return 'ERROR', results, None
    if stop == 'max_actions':
        return 'INCONCLUSIVE', results, 'action_limit'
    if stop == 'replay_interrupted':
        return 'INCONCLUSIVE', results, 'replay_interrupted'
    steps = tuple(steps)
    if (marker and (check_mentions_marker or marker in agent_task) and
            not any(s.get('marker_seen') is True for s in steps) and
            not any(marker in p['page_text'] for p in checkpoints)):
        return 'INCONCLUSIVE', results, 'marker_never_seen'
    if stop == 'model_finished' and not any(
            isinstance(s.get('executed'), list) and
            any(a['type'] not in {'wait', 'screenshot', 'move'} for a in s['executed']) for s in steps):
        return 'INCONCLUSIVE', results, 'no_actions_executed'
    if stop != 'model_finished' or missing:
        return 'INCONCLUSIVE', results, None
    verdict = 'FAIL' if any(r['passed'] is False for r in results) else 'PASS'
    return verdict, results, None
