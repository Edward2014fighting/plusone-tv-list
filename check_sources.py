# -*- coding: utf-8 -*-
"""
+1 TV 直播源自动检测脚本
- 逐源检测：可用性 / 是否假直播(循环片) / 下载速度
- 剔除死源和假源（每个频道至少保留一条线路）
- 每个频道按速度重排，最快的作主线路
- 更新 version.txt 并推送 GitHub（需同目录 .gh_token 文件）
用法: python check_sources.py [--no-push] [--no-wait]
"""
import re, ssl, sys, time, subprocess, datetime, os
import urllib.request, urllib.parse
import concurrent.futures

BASE = os.path.dirname(os.path.abspath(__file__))
M3U = os.path.join(BASE, 'channels.m3u')
VER = os.path.join(BASE, 'version.txt')
TOKEN_FILE = os.path.join(BASE, '.gh_token')
REPORT = os.path.join(BASE, 'check_report.txt')
REPO = 'Edward2014fighting/plusone-tv-list'
RECHECK_WAIT = 20  # 两次抓列表间隔(秒)，判断是否真直播

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPSHandler(context=ctx))
UA = 'Mozilla/5.0 (Linux; Android TV)'


def fetch(url, timeout=15):
    return opener.open(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=timeout)


def parse_m3u(path):
    """返回 [(频道名, 分组, [url,...]), ...]"""
    chans, cur_name, cur_group, urls = [], None, '', []
    for line in open(path, encoding='utf-8', errors='ignore').read().splitlines():
        line = line.strip()
        if line.startswith('#EXTINF'):
            m = re.search(r'group-title="([^"]*)"[^,]*,(.+)$', line)
            if urls and cur_name:
                chans.append((cur_name, cur_group, urls)); urls = []
            cur_name = m.group(2).strip() if m else line.split(',')[-1]
            cur_group = m.group(1) if m else ''
        elif line.startswith('http') and cur_name:
            urls.append(line)
    if urls and cur_name:
        chans.append((cur_name, cur_group, urls))
    return chans


def resolve(url, depth=4, timeout=15):
    """跟进跳转壳/主列表，直到拿到真正的媒体列表(#EXTINF + 分片)。返回 (文本, 最终url) 或 None"""
    for _ in range(depth):
        try:
            d = fetch(url, timeout).read(600000).decode('utf-8', 'ignore')
        except Exception:
            return None
        entries = [x.strip() for x in d.splitlines() if x.strip() and not x.startswith('#')]
        if '#EXTINF' in d and entries and not all(e.endswith('.m3u8') for e in entries):
            return d, url
        if entries:  # 还是壳/主列表：跟进第一条
            url = entries[0] if entries[0].startswith('http') else urllib.parse.urljoin(url, entries[0])
            continue
        return None
    return None


def test_url(url, wait=RECHECK_WAIT, do_wait=True):
    """返回 dict: status(ok/dead/fake), speed(Mbps), note"""
    r = {'status': 'dead', 'speed': 0.0, 'note': ''}
    res = resolve(url)
    if not res:
        r['note'] = '无法连接或跳转壳解析失败'; return r
    d1, u1 = res
    segs1 = [x.strip() for x in d1.splitlines() if x.strip() and not x.startswith('#')]
    ms1 = re.search(r'#EXT-X-MEDIA-SEQUENCE:(\d+)', d1)
    if not segs1:
        r['note'] = '列表里没有分片'; return r
    if '#EXT-X-ENDLIST' in d1:
        r['status'] = 'fake'; r['note'] = '点播/录像(ENDLIST)'; return r
    if do_wait:
        time.sleep(wait)
    live = False
    try:
        res2 = resolve(url)
        if res2:
            d2, _ = res2
            segs2 = [x.strip() for x in d2.splitlines() if x.strip() and not x.startswith('#')]
            ms2 = re.search(r'#EXT-X-MEDIA-SEQUENCE:(\d+)', d2)
            seq1 = ms1.group(1) if ms1 else None
            seq2 = ms2.group(1) if ms2 else None
            if segs2 and (seq1 != seq2 or segs1[-1] != segs2[-1]):
                live = True  # 内层序号前进或最新分片变化 = 真直播
    except Exception:
        pass
    if not live:
        r['status'] = 'fake'; r['note'] = '内层序号与分片20秒不变=循环片源'; return r
    # 测速：下载最后一个真实分片
    seg = segs1[-1]
    base = u1.rsplit('/', 1)[0]
    try:
        seg_url = seg if seg.startswith('http') else urllib.parse.urljoin(base, seg)
        t0 = time.time(); resp = fetch(seg_url, 18); total = 0
        while time.time() - t0 < 6:
            b = resp.read(65536)
            if not b: break
            total += len(b)
        dt = max(time.time() - t0, 0.001)
        r['speed'] = round(total * 8 / dt / 1e6, 2)
        r['note'] = '真直播'
    except Exception as e:
        r['note'] = '能播但测速失败:' + str(e)[:40]
    r['status'] = 'ok'
    return r


def bump_version():
    today = datetime.date.today().strftime('%Y.%m.%d')
    cur = open(VER, encoding='utf-8').read().strip() if os.path.exists(VER) else ''
    m = re.match(r'(\d{4}\.\d{2}\.\d{2})\.v(\d+)$', cur)
    if m and m.group(1) == today:
        return f'{today}.v{int(m.group(2)) + 1}'
    return f'{today}.v1'


def git_push():
    if not os.path.exists(TOKEN_FILE):
        return '未找到 .gh_token，跳过推送（仅本地更新）'
    token = open(TOKEN_FILE, encoding='utf-8').read().strip()
    url = f'https://Edward2014fighting:{token}@github.com/{REPO}.git'
    def run(*cmd):
        return subprocess.run(cmd, cwd=BASE, capture_output=True, text=True, timeout=120)
    run('git', 'add', 'channels.m3u', 'version.txt')
    c = run('git', 'commit', '-m', '自动检测：剔除死源/假源，按速度重排主线路')
    p = run('git', 'push', url, 'HEAD:main')
    out = (p.stdout + p.stderr).strip()
    if p.returncode == 0:
        return '推送成功'
    # 远程有新提交时：拉取最新 -> 重写文件 -> 重新提交推送
    f = run('git', 'fetch', url, 'main')
    if f.returncode != 0:
        return '推送失败: ' + out[:200]
    keep_m3u = open(M3U, encoding='utf-8').read()
    keep_ver = open(VER, encoding='utf-8').read()
    run('git', 'reset', '--hard', 'FETCH_HEAD')
    open(M3U, 'w', encoding='utf-8').write(keep_m3u)
    open(VER, 'w', encoding='utf-8').write(keep_ver)
    run('git', 'add', 'channels.m3u', 'version.txt')
    run('git', 'commit', '-m', '自动检测：剔除死源/假源，按速度重排主线路')
    p2 = run('git', 'push', url, 'HEAD:main')
    return '推送成功(重放)' if p2.returncode == 0 else '推送失败: ' + (p2.stdout + p2.stderr)[:200]


def main():
    no_push = '--no-push' in sys.argv
    no_wait = '--no-wait' in sys.argv
    chans = parse_m3u(M3U)
    wait = 0 if no_wait else RECHECK_WAIT
    print(f'共 {len(chans)} 个频道，开始检测（{len(chans)} 个源，约需 {2 + (wait//10 if wait else 0)} 分钟）...')

    # 并发测所有 URL
    all_urls = sorted({u for _, _, us in chans for u in us})
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(test_url, u, wait, bool(wait)): u for u in all_urls}
        for f in concurrent.futures.as_completed(futs):
            results[futs[f]] = f.result()

    # 汇总 + 剔除
    lines = ['#EXTM3U',
             '# +1 TV 专属直播源清单：自动检测维护（剔除死源/假源，最快源作主线路）']
    report = [f'直播源检测报告 {datetime.datetime.now():%Y-%m-%d %H:%M}', '']
    changed = False
    for name, group, urls in chans:
        scored = [(u, results[u]) for u in urls]
        alive = [(u, r) for u, r in scored if r['status'] == 'ok']
        alive.sort(key=lambda x: -x[1]['speed'])
        dead = [(u, r) for u, r in scored if r['status'] != 'ok']
        # 每频道至少保留一条线路：全死时保留第一条
        keep = alive if alive else [(urls[0], results[urls[0]])]
        if len(keep) != len(urls):
            changed = True
        for u, r in dead:
            report.append(f'[剔除] {name}  {r["note"]}  {u[:80]}')
        spd = ' / '.join(f'{r["speed"]}Mbps' for _, r in alive) or '无可用'
        report.append(f'[频道] {name}  保留{len(keep)}/{len(urls)}条  {spd}')
        # 频道必须保留在清单里：有活源写活源，全死时写第一条占位（避免频道凭空消失）
        lines.append(f'#EXTINF:-1 tvg-name="{name}" group-title="{group}",{name}')
        lines.extend(u for u, _ in keep)

    open(M3U, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    ver = bump_version()
    if changed:
        open(VER, 'w', encoding='utf-8').write(ver + '\n')
    report.append('')
    report.append(f'清单变化: {"有(已重写+版本 " + ver + ")" if changed else "无(源全部正常，版本不变)"}')
    open(REPORT, 'w', encoding='utf-8').write('\n'.join(report) + '\n')
    print('\n'.join(report))

    if changed and not no_push:
        print('\nGitHub:', git_push())

    # 检查电视端三条更新通道的可达性
    report.append('')
    report.append('[更新通道检查] 电视拉取清单的链路状态：')
    routes = [
        ('ghproxy代理(主路)', 'https://ghproxy.net/https://raw.githubusercontent.com/' + REPO + '/main/channels.m3u'),
        ('raw直连(备路)', 'https://raw.githubusercontent.com/' + REPO + '/main/channels.m3u'),
        ('jsdelivr(备路)', 'https://cdn.jsdelivr.net/gh/Edward2014fighting/plusone-tv-list@main/channels.m3u'),
    ]
    for name, u in routes:
        try:
            t0 = time.time()
            resp = fetch(u, 12)
            n = len(resp.read(200000))
            report.append(f'  {name}: ✅ 可达 {round(time.time()-t0,1)}s / {round(n/1024,1)}KB')
        except Exception as e:
            report.append(f'  {name}: ❌ 不可达 ({str(e)[:40]})')

    print('\n报告已写入', REPORT)


if __name__ == '__main__':
    main()
