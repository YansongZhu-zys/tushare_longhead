import React, { useMemo } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, RefreshCw } from 'lucide-react'
import { fmt, useApi, CHAIN_STATUS, NEWS_STATUS } from '../lib/api'
import { Chart, Panel, Loading, ErrorBox, VerifyBadge, Pct, AXIS, TOOLTIP, TierBadge } from '../lib/ui'
import { minuteOption } from './IndexDetail'

export default function SectorDetail() {
  const { code } = useParams()
  const nav = useNavigate()
  const { data, loading, error, reload } = useApi('/sectors/' + encodeURIComponent(code))
  const opt = useMemo(() => {
    const bars = data?.minute_bars || []
    if (!bars.length) return null
    const prev = data?.sector?.prev_close || (bars[0]?.price / (1 + (bars[0]?.pct_chg || 0) / 100))
    const base = bars[0]?.price && bars[0]?.pct_chg !== undefined ? bars[0].price / (1 + bars[0].pct_chg / 100) : prev
    return minuteOption(bars, base, { name: data?.sector?.name })
  }, [data])

  if (loading && !data) return <Loading height={300} text="加载板块详情…" />
  if (error && !data) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>
  const s = data.sector || {}
  const cls = fmt.pctClass(s.pct_chg)

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">
            <button className="btn btn-sm btn-ghost" onClick={() => nav(-1)}><ArrowLeft size={13} />返回</button>
            {s.name} <span className="dim mono small">{s.code}</span>
            <span className="badge badge-muted">{s.type === 'concept' ? '概念板块' : '行业板块'}</span>
            <VerifyBadge status={s.status} />
          </div>
          <div className="page-sub">{data.data_note || '板块详情 · 分时、成分股、龙头与连板梯队、因果链与相关资讯'}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(6, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">板块涨跌幅</div><div className={`stat-value ${cls}`}>{fmt.pct(s.pct_chg)}</div><div className="stat-sub">成分 {s.member_count ?? '—'} 只</div></div>
        <div className="stat"><div className="stat-label">上涨 / 下跌</div><div className="stat-value" style={{ fontSize: 18 }}><span className="up">{s.up_count ?? '—'}</span> <span className="dim">/</span> <span className="down">{s.down_count ?? '—'}</span></div></div>
        <div className="stat"><div className="stat-label">涨停家数</div><div className="stat-value up" style={{ fontSize: 18 }}>{s.limit_up_count ?? 0}</div></div>
        <div className="stat"><div className="stat-label">板块龙头</div><div className="stat-value" style={{ fontSize: 16 }}>{s.leader_code ? <Link to={'/stocks/' + s.leader_code} className="gold">{s.leader_name}</Link> : '—'}</div><div className="stat-sub">{s.leader_pct !== undefined && s.leader_pct !== null ? fmt.pct(s.leader_pct) : ''}</div></div>
        <div className="stat"><div className="stat-label">成交额</div><div className="stat-value" style={{ fontSize: 18 }}>{fmt.amount(s.amount)}</div></div>
        <div className="stat"><div className="stat-label">板块热度</div><div className="stat-value" style={{ fontSize: 18 }}>{s.heat ?? '—'}</div><div className="stat-sub">截至 {fmt.time(s.as_of)}</div></div>
      </div>

      <div className="grid g-3-2">
        <Panel title={`板块分时 · ${s.name}`} subtitle={`${data.minute_bars?.length || 0} 个时点`}
          extra={<div className="legend"><span><i style={{ background: '#f0b90b' }} />板块指数</span></div>}>
          {opt ? <Chart option={opt} height={300} /> : <div className="note">该板块暂无分时数据（真实模式板块为 MCP 单源日频，分时待接入）。</div>}
        </Panel>
        <div className="col" style={{ gap: 12 }}>
          <Panel title="龙头与领涨" subtitle="领涨股按涨幅排序">
            {(data.leaders || []).length === 0 ? <div className="note">暂无领涨股（真实模式仅对涨停池与自选股有快照）。</div> : (
              <div className="row wrap" style={{ gap: 8 }}>
                {(data.leaders || []).map((l, i) => (
                  <Link key={l.code} to={'/stocks/' + l.code} className="stat clickable" style={{ flex: '1 1 120px', padding: '8px 10px', textDecoration: 'none', borderColor: i === 0 ? 'rgba(240,185,11,0.5)' : undefined }}>
                    <div className="between"><span className="bold">{i === 0 && '👑 '}{l.name}</span><Pct value={l.pct_chg} /></div>
                    <div className="row between" style={{ marginTop: 4 }}><span className="num">{fmt.num(l.price)}</span><span className="xsmall dim">{l.limit_state === 'sealed' ? `${l.board_count || 1} 连板` : l.limit_state === 'broken' ? '炸板' : '正常'}</span></div>
                  </Link>
                ))}
              </div>
            )}
          </Panel>
          <Panel title="板块内连板梯队">
            {(data.ladder || []).length === 0 ? <div className="note">暂无连板股。</div> : (
              <div className="col" style={{ gap: 6 }}>
                {(data.ladder || []).slice().reverse().map((lv) => (
                  <div key={lv.height} className="row" style={{ alignItems: 'flex-start' }}>
                    <span className="badge badge-red" style={{ minWidth: 52, justifyContent: 'center' }}>{lv.height} 连板</span>
                    <div className="pill-row grow">
                      {(lv.stocks || []).map((st) => (
                        <Link key={st.code} to={'/stocks/' + st.code} className="chip"><span>{st.name}</span><span className="dim mono">{st.code}</span></Link>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Panel>
          <Panel title="板块因果链" subtitle="仅在证据门槛满足时展示" extra={<Link to="/news-chains" className="btn btn-xs btn-ghost">因果链中心</Link>}>
            {(data.chains || []).length === 0 ? <div className="note">暂无关联因果链（真实模式不生成因果链）。</div> : (
              <div className="col" style={{ gap: 8 }}>
                {(data.chains || []).map((c) => {
                  const st = CHAIN_STATUS[c.status] || [c.status, 'v-single']
                  return (
                    <Link key={c.id} to={'/news-chains?chain=' + c.id} className="chain-card">
                      <div className="between"><span className="chain-title" style={{ fontSize: 12.5 }}>{c.title}</span><span className={`vbadge ${st[1]}`}>{st[0]}</span></div>
                      <div className="entity-meta" style={{ marginTop: 5 }}><span className="badge badge-muted">{c.direction}</span><span>置信度 {fmt.num(c.confidence, 0)}</span><span>强度 {fmt.num(c.strength, 0)}</span></div>
                    </Link>
                  )
                })}
              </div>
            )}
          </Panel>
        </div>
      </div>

      <div className="grid g-3-2">
        <Panel title={`成分股（${(data.members || []).length}）`} subtitle="点击行进入个股详情" pad={false}>
          {(data.members || []).length === 0 ? <div className="note" style={{ padding: 14 }}>当日暂无成分股快照（真实模式 dc_member 仅作映射参考，行情仅覆盖涨停池与自选股）。</div> : (
            <div className="tbl-wrap" style={{ maxHeight: 440 }}>
              <table className="tbl">
                <thead><tr><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th className="r">成交额</th><th className="r">换手</th><th className="r">量比</th><th>状态</th></tr></thead>
                <tbody>
                  {(data.members || []).map((m) => (
                    <tr key={m.code} className="clickable" onClick={() => nav('/stocks/' + m.code)}>
                      <td><div className="name-cell"><span>{m.name}</span><small>{m.code}</small></div></td>
                      <td className="r num">{fmt.num(m.price)}</td>
                      <td className="r"><Pct value={m.pct_chg} bold /></td>
                      <td className="r num">{fmt.amount(m.amount)}</td>
                      <td className="r num">{fmt.num(m.turnover, 1)}%</td>
                      <td className="r num">{fmt.num(m.volume_ratio, 2)}</td>
                      <td>{m.limit_state === 'sealed' ? <span className="badge badge-red">封板{m.board_count > 1 ? ` ${m.board_count}连板` : ''}</span> : m.limit_state === 'broken' ? <span className="badge badge-amber">炸板</span> : m.limit_state === 'limit_down' ? <span className="badge badge-green">跌停</span> : m.is_suspended ? <span className="badge badge-muted">停牌</span> : <span className="badge badge-muted">正常</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
        <Panel title="板块相关资讯" subtitle={`${(data.news || []).length} 条（已核验/官方单源才可进入因果链证据）`}>
          {(data.news || []).length === 0 ? <div className="note">暂无相关资讯。</div> : (
            <ul className="list-plain">
              {(data.news || []).map((n) => {
                const st = NEWS_STATUS[n.status] || [n.status, 'v-single']
                return (
                  <li key={n.id}>
                    <Link to={'/news-chains?news=' + n.id}>
                      <div className="row" style={{ alignItems: 'flex-start' }}>
                        <span className="dim num" style={{ width: 38, flexShrink: 0 }}>{fmt.hm(n.published_at)}</span>
                        <div className="grow"><div>{n.title}</div><div className="entity-meta" style={{ marginTop: 3 }}><span>{n.source}</span><span className={`vbadge ${st[1]}`}>{st[0]}</span><span className="badge badge-muted">{n.category}</span></div></div>
                      </div>
                    </Link>
                  </li>
                )
              })}
            </ul>
          )}
        </Panel>
      </div>
    </div>
  )
}
