"""组装材料：整理结果 + 代码重算的统计 + 背景核对 + 裁剪过的花名册 → materials.xml，选中的原图复制到 material-images/。只用代码。

用法：python -m wgd.pipeline.materials <期号>
- 每条的统计（几个群、几个人、几条消息、时间跨度）由代码按 msg_ids 重算，不信模型自己数的；
- 花名册只放这次出场的人，带上整理时推断的角色，没依据的写「群友」；
- 不可见昵称：只有一位写「一位无昵称群友」，多位按出场顺序写「匿名群友A/B」；
- 选中的原图复制进 material-images/，成稿时交给模型看。
"""
import json
import re
import shutil
import sys
from html import escape

from wgd.common import Issue, read_json

e = lambda s: escape(str(s), quote=False)
ea = lambda s: escape(str(s), quote=True)


def main():
    P = Issue(sys.argv[1])
    HERE, IMG = P.work, P.images
    res = read_json(HERE / 'topics.json')
    table = read_json(HERE / 'messages.json')
    roster = read_json(HERE / 'roster.json')
    ocr = read_json(HERE / 'ocr.json', {})
    bg = read_json(HERE / 'verify.json', {})
    out_img = HERE / 'material-images'
    shutil.rmtree(out_img, ignore_errors=True)
    out_img.mkdir()

    roles, used = {}, []
    for t in res['topics']:
        for u in t.get('role_updates', []):
            if u.get('speaker_id') and u.get('role'):
                roles[u['speaker_id']] = f"{u['role']}（{u['evidence_note']}）" if u.get('evidence_note') else u['role']
        ids = re.findall(r'P\d{3}', json.dumps(t, ensure_ascii=False))
        used += [i for i in dict.fromkeys(ids) if i not in used and i in roster]
    inv = [i for i in used if roster[i]['status'] == 'invisible']

    start, end = P.window()
    title = f"{end.month}月{end.day}日 周{'一二三四五六日'[end.weekday()]}"
    L = ['<briefing_input>', '  <issue_meta>', f'    <issue_title>{title}</issue_title>',
         f"    <window>{start:%Y-%m-%d %H:%M} ~ {end:%Y-%m-%d %H:%M}</window>", f"    <topic_count>{len(res['topics'])}</topic_count>",
         '    <attachments_note>附带的原图文件就在当前工作目录里，文件名见各 &lt;image file="…"&gt;。</attachments_note>',
         '  </issue_meta>', '', '  <topics>']
    n_img = 0
    for t in res['topics']:
        ids = [i for i in t['msg_ids'] if i in table]
        ms = [table[i] for i in ids]
        groups = sorted({m['group'] for m in ms})
        times = sorted(m['t'] for m in ms)
        uniq = [m for m in ms if not m.get('cross_dup')]
        ct = f' custom_type="{ea(t["custom_type"])}"' if t.get('custom_type') else ''
        L.append(f'    <topic id="{t["topic_id"]}" section="{ea(t.get("section", ""))}" msg_type="{ea(t.get("msg_type", ""))}"{ct} urgent="{str(bool(t.get("urgent"))).lower()}" depth="{ea(t.get("depth", "full"))}">')
        L.append(f'      <headline>{e(t.get("headline", ""))}</headline>')
        L.append(f'      <goal>{e(t.get("goal", ""))}</goal>')
        span = f'{times[0][:11]} ~ {times[-1][6:11]}' if times else ''
        L.append(f'      <stats readonly="true" groups="{len(groups)}" speakers="{len({m["pid"] for m in ms})}" msgs="{len(ms)}" unique_msgs="{len(uniq)}" time_span="{span}">')
        L.append(f'        覆盖群：{"、".join(groups)}')
        L.append('      </stats>')
        L.append(f'      <topic_summary>{e(t.get("topic_summary", ""))}</topic_summary>')
        kf = t.get('key_facts', [])
        L.append('      <key_facts>' if kf else '      <key_facts/>')
        L += [f'        <fact label="{ea(f.get("label", ""))}" msg_ids="{",".join(f.get("msg_ids", []))}">{e(f.get("value", ""))}</fact>' for f in kf]
        if kf:
            L.append('      </key_facts>')
        L.append('      <perspectives>')
        for p in t.get('perspectives', []):
            L.append(f'        <person id="{p.get("speaker_id", "")}" stance="{ea(p.get("stance", ""))}">')
            L += [f'          <point msg_ids="{",".join(x.get("msg_ids", []))}">{e(x.get("text", ""))}</point>' for x in p.get('points', [])]
            L.append('        </person>')
        L.append('      </perspectives>')
        qs = t.get('quotes', [])
        L.append('      <quotes>' if qs else '      <quotes/>')
        L += [f'        <quote msg_id="{q.get("msg_id", "")}" speaker_id="{q.get("speaker_id", "")}">{e(q.get("text", ""))}</quote>' for q in qs]
        if qs:
            L.append('      </quotes>')
        lk = t.get('links', [])
        L.append('      <links>' if lk else '      <links/>')
        for x in lk:
            L += [f'        <link msg_id="{x.get("msg_id", "")}" fetch_status="not_fetched">', f'          <title>{e(x.get("title", ""))}</title>', f'          <url>{e(x.get("url", ""))}</url>', '        </link>']
        if lk:
            L.append('      </links>')
        imgs = [x for x in t.get('selected_images', []) if x.get('file') and ocr.get(x['file'], {}).get('status') == 'readable' and (IMG / x['file']).exists()]
        L.append('      <images>' if imgs else '      <images/>')
        for x in imgs:
            n_img += 1
            shutil.copy(IMG / x['file'], out_img / x['file'])
            L += [f'        <image ref="IMG_{n_img:02d}" msg_id="{x.get("msg_id", "")}" file="{x["file"]}" kind="{x.get("img_kind", "")}" attached="true">',
                  f'          <ocr_digest>{e(x.get("ocr_digest", ""))}</ocr_digest>', '        </image>']
        if imgs:
            L.append('      </images>')
        gaps = t.get('gaps', [])
        L.append('      <gaps>' if gaps else '      <gaps/>')
        L += [f'        <gap>{e(g)}</gap>' for g in gaps]
        if gaps:
            L.append('      </gaps>')
        b = bg.get(t['topic_id'], {})
        bl, cl = b.get('background', []), b.get('checks', [])
        L.append('      <background>' if bl else '      <background/>')
        L += [f'        <fact status="已核实" source="{ea(x.get("url", ""))}">{e(x.get("fact", ""))}</fact>' for x in bl if isinstance(x, dict)]
        if bl:
            L.append('      </background>')
        nl = [x for x in b.get('names', []) if isinstance(x, dict) and x.get('name') and x.get('what')]
        if nl:   # 联网查到的「这个名字是什么」，成稿时拿来交代读者不认识的名字
            L.append('      <names>')
            L += [f'        <name is="{ea(x["name"])}">{e(x["what"])}</name>' for x in nl]
            L.append('      </names>')
        L.append('      <checks>' if cl else '      <checks/>')
        L += [f'        <check>{e(c)}</check>' for c in cl]
        if cl:
            L.append('      </checks>')
        L += ['    </topic>', '']
    L += ['  </topics>', '', '  <roster role="reference_appendix" scope="topics_in_this_request">']
    for i in used:
        r = roster[i]
        if r['status'] == 'invisible':
            d = ['display=一位无昵称群友', 'subsequent_ref=该群友'] if len(inv) == 1 else [f'display=匿名群友{chr(65 + inv.index(i))}']
        else:
            d = [f"display={r['display']}"]
        L.append('    ' + ' | '.join([i, *d, f"role={roles.get(i) or r.get('role_hint') or '群友'}", f"status={r['status']}"]))
    L += ['  </roster>', '</briefing_input>']
    (HERE / 'materials.xml').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('话题', len(res['topics']), '花名册', len(used), '人（不可见', len(inv), '）原图', n_img, '张', '字符', len('\n'.join(L)))


if __name__ == '__main__':
    main()
