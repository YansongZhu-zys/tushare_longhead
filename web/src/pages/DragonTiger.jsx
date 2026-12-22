import React, { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { RefreshCw, Search } from 'lucide-react'
import { api, fmt } from '../lib/api'
import { Drawer, Panel, Loading, ErrorBox, VerifyBadge, Badge, Pct, KV, toast } from '../lib/ui'

const SORTS = [{ key: 'net_desc', label: '净买额降序' }, { key: 'net_asc', label: '净卖额降序' }, { key: 'buy_desc', label: '买入额降序' }, { key: 'inst_desc', label: '机构净额降序' }]

export default function DragonTiger() {
  const nav = useNavigate()
  const [f, setF] = useState({ q: '', reason: '', version: '', status: '', sort: 'net_desc' })
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [sel, setSel] = useState(null)
  const [detail, setDetail] = useState(null)
  const [dLoading, setDLoading] = useState(false)

  const load = async (silent = false) => {
    if (!silent) setLoading(true)
    setError('')
    const qs = new URLSearchParams()
    Object.entries(f).forEach(([k, v]) => { if (v !== '' && v !== null && v !== undefined) qs.set(k, v) })
    try { setData(await api('/dragon-tiger?' + qs.toString())) } catch (e) { setError(e.message) } finally { setLoading(false) }
  }
  useEffect(() => { const t = setTimeout(() => load(), 150); return () => clearTimeout(t) }, [f])

  const open = async (id) => {
    setSel(id); setDetail(null); setDLoading(true)
    try { setDetail(await api('/dragon-tiger/' + encodeURIComponent(id))) } catch (e) { toast(e.message, 'error') } finally { setDLoading(false) }
  }

  const d = data
  const sum = d?.summary || {}
  const reasons = sum.reasons || []
  const items = d?.items || []

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">龙虎榜 <span className="badge badge-blue">{d?.trade_date || '—'}</span>{d?.mode === 'live' && <span className="badge badge-green">真实模式 · MCP 单源</span>}</div>
          <div className="page-sub">{d?.data_note || '龙虎榜发布与修订追踪。'} 发布状态：{sum.publish_time || '—'}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={() => load()}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">上榜记录</div><div className="stat-value">{sum.total_records ?? 0}</div><div className="stat-sub">筛选后 {sum.filtered_records ?? 0} 条</div></div>
        <div className="stat"><div className="stat-label">总买入</div><div className="stat-value up" style={{ fontSize: 17 }}>{fmt.amount(sum.total_buy)}</div></div>
        <div className="stat"><div className="stat-label">总卖出</div><div className="stat-value down" style={{ fontSize: 17 }}>{fmt.amount(sum.total_sell)}</div></div>
        <div className="stat"><div className="stat-label">净买入</div><div className={`stat-value ${fmt.pctClass(sum.total_net)}`} style={{ fontSize: 17 }}>{fmt.amount(sum.total_net)}</div></div>
        <div className="stat"><div className="stat-label">机构净额</div><div className={`stat-value ${fmt.pctClass(sum.inst_net)}`} style={{ fontSize: 17 }}>{fmt.amount(sum.inst_net)}</div></div>
        <div className="stat"><div className="stat-label">临时版 / 冲突</div><div className="stat-value" style={{ fontSize: 17 }}><span className="warnc">{sum.provisional_count ?? 0}</span> <span className="dim">/</span> <span className="dangerc">{sum.conflict_count ?? 0}</span></div><div className="stat-sub">修订 {sum.revised_count ?? 0} 条</div></div>
        <div className="stat"><div className="stat-label">已核验 / 单源</div><div className="stat-value" style={{ fontSize: 17 }}><span className="okc">{sum.verified_count ?? 0}</span> <span className="dim">/</span> <span className="blue">{sum.single_source_count ?? 0}</span></div><div className="stat-sub">数据状态 {sum.data_status || '—'}</div></div>
      </div>

      <Panel pad={false} title="筛选" >
        <div className="panel-body row wrap" style={{ gap: 8 }}>
          <div style={{ position: 'relative', width: 220 }}>
            <Search size={13} style={{ position: 'absolute', left: 8, top: 8, color: '#607190' }} />
            <input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="代码 / 名称" style={{ paddingLeft: 26 }} />
          </div>
          <select value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} style={{ width: 300 }}>
            <option value="">全部上榜原因</option>
            {reasons.map(([code, text]) => <option key={code} value={code}>{code} · {text}</option>)}
          </select>
          <select value={f.version} onChange={(e) => setF({ ...f, version: e.target.value })} style={{ width: 130 }}>
            <option value="">全部版本</option><option value="final">最终版</option><option value="provisional">临时版</option><option value="revised">已修订</option>
          </select>
          <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })} style={{ width: 130 }}>
            <option value="">全部核验状态</option><option value="verified">已验证</option><option value="single_source">单源</option><option value="conflict">冲突</option><option value="corrected">已修订</option>
          </select>
          <select value={f.sort} onChange={(e) => setF({ ...f, sort: e.target.value })} style={{ width: 150 }}>
            {SORTS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
          </select>
          <button className="btn btn-sm btn-ghost" onClick={() => setF({ q: '', reason: '', version: '', status: '', sort: 'net_desc' })}>重置</button>
        </div>
      </Panel>

      <Panel pad={false} title={`龙虎榜明细（${items.length}）`} subtitle="点击行查看买卖五席位、机构净额、修订对比与双源冲突说明">
        {loading && !d ? <Loading /> : error && !d ? <div style={{ padding: 12 }}><ErrorBox error={error} onRetry={() => load()} /></div> : (
          <div className="tbl-wrap" style={{ maxHeight: 560 }}>
            <table className="tbl">
              <thead><tr><th>名称</th><th className="r">收盘</th><th className="r">涨跌幅</th><th>上榜原因</th><th className="r">买入额</th><th className="r">卖出额</th><th className="r">净额</th><th className="r">机构净额</th><th>席位</th><th>版本</th><th>核验</th></tr></thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id} className={`clickable ${sel === r.id ? 'selected' : ''}`} onClick={() => open(r.id)}>
                    <td><div className="name-cell"><span className="bold">{r.name}</span><small>{r.code}</small></div></td>
                    <td className="r num">{fmt.num(r.close)}</td>
                    <td className="r"><Pct value={r.pct_chg} bold /></td>
                    <td className="wrap small">{r.reason_code} · {r.reason}</td>
                    <td className="r num">{fmt.amount(r.buy_amount)}</td>
                    <td className="r num">{fmt.amount(r.sell_amount)}</td>
                    <td className={`r num bold ${fmt.pctClass(r.net_amount)}`}>{fmt.amount(r.net_amount)}</td>
                    <td className={`r num ${fmt.pctClass(r.inst_net)}`}>{fmt.amount(r.inst_net)}</td>
                    <td className="c num">{r.seat_count}</td>
                    <td><span className={`vbadge ${r.version === 'final' ? 'v-ok' : r.version === 'provisional' ? 'v-prov' : 'v-fixed'}`}>{r.version === 'final' ? '最终版' : r.version === 'provisional' ? '临时版' : '已修订'}</span></td>
                    <td><VerifyBadge status={r.status} />{r.notes && <div className="xsmall warnc">{r.notes}</div>}</td>
                  </tr>
                ))}
                {items.length === 0 && <tr><td colSpan={11} className="tbl-empty">没有符合条件的龙虎榜记录</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Drawer open={!!sel} onClose={() => { setSel(null); setDetail(null) }} width={720}
        title={detail ? `${detail.name} · 龙虎榜详情` : '龙虎榜详情'}
        subtitle={detail ? `${detail.code} · ${detail.trade_date} · ${detail.reason_code} ${detail.reason}` : ''}>
        {dLoading && <Loading />}
        {detail && (
          <div className="col" style={{ gap: 12 }}>
            <div className="row wrap" style={{ gap: 8 }}>
              <VerifyBadge status={detail.status} />
              <span className={`vbadge ${detail.version === 'final' ? 'v-ok' : 'v-prov'}`}>{detail.version === 'final' ? '最终版' : detail.version === 'provisional' ? '临时版' : '已修订'}</span>
              <button className="btn btn-xs btn-blue" onClick={() => { setSel(null); nav('/stocks/' + detail.code) }}>进入个股详情 →</button>
            </div>
            {detail.notes && <div className={`callout ${detail.status === 'conflict' ? 'danger' : 'warn'}`}>{detail.notes}</div>}
            <div className="stat-row" style={{ gridTemplateColumns: 'repeat(4, minmax(0,1fr))' }}>
              <div className="stat"><div className="stat-label">买入额</div><div className="stat-value up" style={{ fontSize: 16 }}>{fmt.amount(detail.buy_amount)}</div></div>
              <div className="stat"><div className="stat-label">卖出额</div><div className="stat-value down" style={{ fontSize: 16 }}>{fmt.amount(detail.sell_amount)}</div></div>
              <div className="stat"><div className="stat-label">净买额</div><div className={`stat-value ${fmt.pctClass(detail.net_amount)}`} style={{ fontSize: 16 }}>{fmt.amount(detail.net_amount)}</div></div>
              <div className="stat"><div className="stat-label">机构净额</div><div className={`stat-value ${fmt.pctClass(detail.inst_net)}`} style={{ fontSize: 16 }}>{fmt.amount(detail.inst_net)}</div></div>
            </div>
            <div className="grid g2" style={{ gap: 10 }}>
              <div>
                <div className="bold mb8">买入前五席位</div>
                <table className="tbl compact">
                  <thead><tr><th>#</th><th>营业部 / 机构</th><th className="r">买入</th><th className="r">卖出</th><th className="r">净额</th></tr></thead>
                  <tbody>
                    {(detail.seats_buy || []).map((s) => (
                      <tr key={'b' + s.rank}><td className="dim">{s.rank}</td><td>{s.is_institution && <Badge tone="purple">机构</Badge>} {s.seat_name}</td><td className="r num">{fmt.amount(s.buy)}</td><td className="r num">{fmt.amount(s.sell)}</td><td className={`r num ${fmt.pctClass(s.net)}`}>{fmt.amount(s.net)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div>
                <div className="bold mb8">卖出前五席位</div>
                <table className="tbl compact">
                  <thead><tr><th>#</th><th>营业部 / 机构</th><th className="r">买入</th><th className="r">卖出</th><th className="r">净额</th></tr></thead>
                  <tbody>
                    {(detail.seats_sell || []).map((s) => (
                      <tr key={'s' + s.rank}><td className="dim">{s.rank}</td><td>{s.is_institution && <Badge tone="purple">机构</Badge>} {s.seat_name}</td><td className="r num">{fmt.amount(s.buy)}</td><td className="r num">{fmt.amount(s.sell)}</td><td className={`r num ${fmt.pctClass(s.net)}`}>{fmt.amount(s.net)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <div className="bold mb8">双源对账</div>
              <div className="grid g2" style={{ gap: 10 }}>
                {[['主源 A', detail.source_a], ['辅源 B', detail.source_b]].map(([label, s]) => (
                  <div key={label} className="callout">
                    <div className="row between"><b>{label} · {s?.label || '—'}</b><span className="xsmall dim">{s?.time ? fmt.time(s.time) : ''}</span></div>
                    {s ? <div className="mt8 small">买入 {fmt.amount(s.buy)} · 卖出 {fmt.amount(s.sell)} · 净额 {fmt.amount(s.net)} · 机构净额 {fmt.amount(s.inst_net)}</div> : <div className="note mt8">该源不可用或未返回数据</div>}
                  </div>
                ))}
              </div>
              <div className="note mt8">对账容差：买卖净额差异 ≤ max(1 元, 1%)；超出容差记为冲突（conflict），主源 A 权威、不取平均、不静默覆盖，并保留修订记录。</div>
            </div>
            {Array.isArray(detail.revision) && detail.revision.length > 0 && (
              <div>
                <div className="bold mb8">修订记录</div>
                <table className="tbl compact">
                  <thead><tr><th>时间</th><th>版本</th><th>字段</th><th className="r">原值</th><th className="r">新值</th><th>原因</th></tr></thead>
                  <tbody>
                    {detail.revision.map((r, i) => (
                      <tr key={i}><td className="small">{fmt.time(r.at || r.time)}</td><td><span className="badge badge-muted">{r.version || '—'}</span></td><td>{r.field || (r.changed || []).join('、')}</td><td className="r num">{fmt.amount(r.before ?? r.old)}</td><td className="r num">{fmt.amount(r.after ?? r.new)}</td><td className="small muted">{r.reason || '—'}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="note">数据截至 {fmt.time(detail.as_of)} · 龙虎榜正式发布后仍可能修订，最终版以交易所披露为准。</div>
          </div>
        )}
      </Drawer>
    </div>
  )
}
