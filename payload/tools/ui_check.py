#!/usr/bin/env python3
"""Real-browser UI hygiene & screenshot probe (Python 3.9+); requires optional playwright package."""
import argparse
import json
import sys
from pathlib import Path


def run(url, output_dir, executable=None):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "FAIL: playwright is not installed. Run `python3 -m pip install playwright` and install Chromium first.",
            file=sys.stderr,
        )
        return None

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {
        'tool': 'tools/ui_check.py',
        'url': url,
        'scope': (
            'Checks runtime JS errors, viewport overflow, accessible names, and touch-target sizes only; '
            'visual hierarchy and aesthetics still require human review of desktop.png and mobile.png.'
        ),
        'viewports': {},
    }

    with sync_playwright() as p:
        launch_opts = {'headless': True}
        if executable:
            launch_opts['executable_path'] = executable
        browser = p.chromium.launch(**launch_opts)
        for label, width, height in [('desktop', 1440, 900), ('mobile', 390, 844)]:
            page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=1)
            runtime_errors = []
            page.on('pageerror', lambda exc: runtime_errors.append(f'pageerror: {exc}'))
            page.on('console', lambda msg: runtime_errors.append(f'console.error: {msg.text}') if msg.type == 'error' else None)

            wait_mode = 'load' if url.startswith('file://') else 'networkidle'
            page.goto(url, wait_until=wait_mode)

            shot = out / f'{label}.png'
            page.screenshot(path=str(shot), full_page=True)
            facts = page.evaluate('''() => {
              const items = [...document.querySelectorAll('button,[role="button"],a[href]')].filter(el => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
              });
              return {
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                controls: items.map(el => ({
                  tag: el.tagName.toLowerCase(),
                  isButton: el.tagName.toLowerCase() === 'button' || el.getAttribute('role') === 'button',
                  name: (el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || '').trim(),
                  compact: el.getAttribute('data-compact') === 'true',
                  width: Math.round(el.getBoundingClientRect().width),
                  height: Math.round(el.getBoundingClientRect().height)
                }))
              };
            }''')
            buttons = [c for c in facts['controls'] if c['isButton'] or c['compact']]
            standard_btns = [c for c in buttons if not c['compact']]
            compact_btns = [c for c in buttons if c['compact']]
            checks = {
                'U01_zero_runtime_errors': len(runtime_errors) == 0,
                'U02_no_horizontal_overflow': facts['scrollWidth'] <= facts['innerWidth'],
                'U03_accessible_names': all(bool(c['name']) for c in facts['controls']),
                'U04_touch_targets': (
                    all(c['width'] >= 40 and c['height'] >= 40 for c in standard_btns)
                    and all(c['width'] >= 24 and c['height'] >= 24 for c in compact_btns)
                ),
            }
            report['viewports'][label] = {
                'status': 'PASS' if all(checks.values()) else 'FAIL',
                'checks': checks,
                'runtime_errors': runtime_errors,
                'screenshot': str(shot),
                'control_count': len(facts['controls']),
            }
            page.close()
        browser.close()

    report['overall'] = 'PASS' if all(v['status'] == 'PASS' for v in report['viewports'].values()) else 'FAIL'
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description='Muse v3.2 framework-neutral real-browser UI check')
    parser.add_argument('--url', required=True, help='Preview URL (http://... or file://...)')
    parser.add_argument('--output', default='reports/ui-check', help='Output directory for screenshots and report.json')
    parser.add_argument('--executable', help='Optional Chromium executable path')
    args = parser.parse_args()

    result = run(args.url, args.output, args.executable)
    if result is None:
        return 2
    print(json.dumps(
        {
            'overall': result['overall'],
            'viewports': {k: {'status': v['status'], 'checks': v['checks']} for k, v in result['viewports'].items()},
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0 if result['overall'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
