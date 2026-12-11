"""Stage a Sandbox-only preview optimization without modifying runtime files."""
import argparse
import ast
import difflib
from pathlib import Path

PATH = Path('backend/market_lab/hilega_production_workspace_v1.py')
ROUTES = ('manual_sandbox_buy_review_ladder', 'manual_sandbox_buy_review',
          'manual_sandbox_buy_confirm')


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected source anchor: {old}')
    return text.replace(old, new, 1)


def patch_source(source):
    module = ast.parse(source)
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    if not all(name in functions for name in ('manual_trade_preview', *ROUTES)):
        raise ValueError('Expected preview and Sandbox handlers')
    lines = source.splitlines(keepends=True)
    for name in sorted(('manual_trade_preview', *ROUTES), key=lambda n: functions[n].lineno, reverse=True):
        node = functions[name]
        body = ''.join(lines[node.lineno-1:node.end_lineno])
        if name == 'manual_trade_preview':
            body = replace_once(body,
                'def manual_trade_preview(actor=Depends(authorize), signal_only: bool = False):',
                '''def manual_trade_preview(actor=Depends(authorize), signal_only: bool = False):
    return _manual_trade_preview(actor, signal_only=signal_only)


def _manual_trade_preview(actor, *, signal_only=False, sandbox_only=False):''')
            body = replace_once(body, "wait['manual_buy_enabled'] = manual_buy_enabled()",
                                "wait['manual_buy_enabled'] = not sandbox_only and manual_buy_enabled()")
            body = replace_once(body,
                'or not _manual_preview_chain_verified(STEP_AUDIT_PATH)):',
                'or (not sandbox_only and not _manual_preview_chain_verified(STEP_AUDIT_PATH))):')
        else:
            body = replace_once(body, 'manual_trade_preview(actor)',
                                '_manual_trade_preview(actor, sandbox_only=True)')
        lines[node.lineno-1:node.end_lineno] = body.splitlines(keepends=True)
    result = ''.join(lines)
    compile(result, str(PATH), 'exec')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    original = PATH.read_text()
    candidate = patch_source(original)
    patch = ''.join(difflib.unified_diff(
        original.splitlines(keepends=True), candidate.splitlines(keepends=True),
        fromfile=f'a/{PATH}', tofile=f'b/{PATH}'))
    with args.output.open('x') as handle:
        handle.write(patch)
    print(f'SANDBOX_FAST_BUY_PATCH_STAGED: {args.output}')
