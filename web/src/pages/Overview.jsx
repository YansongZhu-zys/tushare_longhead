import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Activity, ArrowUpRight, Bell, Flame, Newspaper, RefreshCw, Sparkles, Star, TrendingUp } from 'lucide-react'
import { api, fmt, useApi, REGIME_LABEL, REGIME_ORDER, NEWS_STATUS } from '../lib/api'
import { useApp } from '../App'
import { useRealtime } from '../lib/rt'
import { Chart, Panel, Loading, ErrorBox, Badge, Pct, VerifyBadge, Tabs, toast, Spinner } from '../lib/ui'

const RANK_TABS = [
  { key: 'gainers', label: '涨幅榜' }, { key: 'losers', label: '跌幅榜' }, { key: 'amount', label: '成交额' },
  { key: 'turnover', label: '换手率' }, { key: 'volume_ratio', label: '量比' }, { key: 'speed', label: '涨速' },
]

function gaugeOption(score, label) {
  return {
    series: [{
      type: 'gauge', startAngle: 210, endAngle: -30, min: 0, max: 100, radius: '96%', center: ['50%', '58%'],
      progress: { show: true, width: 12, itemStyle: { color: score >= 65 ? '#f5455c' : score >= 45 ? '#f0b90b' : '#1fc08a' } },
      axisLine: { lineStyle: { width: 12, color: [[1, '#1c2942']] } },
      axisTick: { show: false }, splitLine: { show: false }, axisLabel: { show: false }, pointer: { show: false },
      anchor: { show: false }, title: { show: true, offsetCenter: [0, '40%'], color: '#8b9bb4', fontSize: 11 },
      detail: { valueAnimation: true, offsetCenter: [0, '0%'], formatter: (v) => `${Math.round(v)}`, color: '#e7eef8', fontSize: 26, fontWeight: 700 },
      data: [{ value: score, name: `情绪温度 · ${label}` }],
    }],
  }
}

export default function Overview() {
  const { meta, refreshMeta } = useApp()
  const nav = useNavigate()
  const [date, setDate] = useState(() => (new URLSearchParams(window.location.search).get('date') === '2026-12-18' ? '2026-12-18' : ''))
  const path = '/overview' + (date ? `?date=${date}` : '')
  const { data, loading, error, reload, setData } = useApi(path)
  const [tab, setTab] = useState('gainers')
  const [live, setLive] = useState(null)
  const [briefBusy, setBriefBusy] = useState(false)
  const timer = useRef(null)

  useEffect(() => { setLive(null) }, [date, meta?.data_mode])

  useRealtime((env) => {
    if (meta?.data_mode === 'live' || date === '2026-12-18') return
    if (env.type === 'market.tick') {
      setLive(env.data)
      if (env.data.scenario && env.data.scenario !== 'D0' && env.data.scenario !== 'D2') return
    } else if (['anomaly.created', 'news.ingested', 'ranking.updated', 'brief.updated'].includes(env.type)) {
      clearTimeout(timer.current)
      timer.current = setTimeout(() => reload(), 800)
    }
  })
  useEffect(() => () => clearTimeout(timer.current), [])

  const d = data
  const idxList = useMemo(() => {
    if (!d) return []
    const map = {}
    if (live && live.indices) live.indices.forEach((x) => { map[x.code || x.ts_code] = x })
    return (d.indices || []).map((i) => {
      const t = map[i.code] || map[i.code.split('.')[0]]
      return t ? { ...i, price: t.price ?? i.price, pct_chg: t.pct_chg ?? i.pct_chg } : i
    })
  }, [d, live])
  const stats = live?.stats ? { ...d?.stats, ...live.stats } : (d?.stats || {})
  const sentiment = d?.sentiment || {}
  const phaseLabel = live?.stats?.phase || sentiment.phase || '—'
  const regimeCode = live?.stats?.regime || sentiment.regime || ''
  const sentimentScore = live?.stats?.regime_score ?? sentiment.score ?? 0
  const sectors = d?.sectors || []
  const maxAbs = Math.max(1, ...sectors.map((s) => Math.abs(s.pct_chg || 0)))
  const alerts = d?.alerts || []
  const ladder = d?.ladder_summary || { levels: [] }

  const genBrief = async () => {
    setBriefBusy(true)
    try {
      const res = await api('/ai/daily-brief', { method: 'POST' })
      toast(`AI 日报已生成（${res.brief?.meta?.label || '完成'}）`, 'ok')
      reload()
    } catch (e) { toast(e.message, 'error') } finally { setBriefBusy(false) }
  }

  if (loading && !d) return <Loading height={320} text="加载行情总览…" />
  if (error && !d) return <ErrorBox error={error} onRetry={reload} />

  const brief = d?.brief
  const metaInfo = d?.meta || {}

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">
            行情总览
            <span className="badge badge-gold">{metaInfo.trade_date}</span>
            <span className="badge badge-blue">{phaseLabel} · {fmt.int(sentimentScore)} 分</span>
            {meta?.data_mode === 'demo' && (
              <div className="tabs" style={{ marginLeft: 4 }}>
                <button className={`tab ${date !== '2026-12-18' ? 'active' : ''}`} onClick={() => setDate('')}>D1 · 12-22 扩散日</button>
                <button className={`tab ${date === '2026-12-18' ? 'active' : ''}`} onClick={() => setDate('2026-12-18')}>D2 · 12-18 退潮日</button>
              </div>
            )}
          </div>
          <div className="page-sub">D1（2026-12-22，情绪扩散）与 D2（2026-12-18，情绪退潮）为两个独立演示情景日，并非连续交易日；所有数据均为演示合成或真实源标注。{live?.clock && <span className="gold"> 实时时钟 {live.clock}</span>}</div>
        </div>
        <div className="page-actions">
          <button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button>
          <Link to="/strategies/hot-stocks" className="btn btn-sm btn-blue"><Flame size={12} />热门个股策略</Link>
        </div>
      </div>

      {/* 指数卡片 */}
      <div className="grid g6">
        {idxList.map((i) => {
          const cls = fmt.pctClass(i.pct_chg)
          const sparkColor = cls === 'up' ? '#f5455c' : cls === 'down' ? '#1fc08a' : '#8b9bb4'
          const spark = i.spark || []
          return (
            <div key={i.code} className="idx-card" onClick={() => nav('/indices/' + i.code.split('.')[0])}>
              <div className="idx-name">
                <span className="row" style={{ gap: 5 }}>{i.name}<VerifyBadge status={i.status} /></span>
                <ArrowUpRight size={12} color="#607190" />
              </div>
              <div className={`idx-price ${cls}`}>{fmt.num(i.price)}</div>
              <div className="idx-foot">
                <span className={`pct ${cls} bold`}>{fmt.pct(i.pct_chg)}</span>
                <span className="dim">{fmt.amount(i.amount)}</span>
              </div>
              {spark.length > 1 && (
                <svg width="100%" height="22" viewBox={`0 0 120 22`} preserveAspectRatio="none" style={{ marginTop: 5, display: 'block' }}>
                  {(() => {
                    const mn = Math.min(...spark), mx = Math.max(...spark), sp = mx - mn || 1
                    const pts = spark.map((v, k) => `${(k / (spark.length - 1)) * 120},${20 - ((v - mn) / sp) * 17}`).join(' ')
                    return <polyline points={pts} fill="none" stroke={sparkColor} strokeWidth="1.4" />
                  })()}
                </svg>
              )}
            </div>
          )
        })}
      </div>

      {/* 情绪 + 数据质量 */}
      <div className="grid g-3-2">
        <Panel title="市场情绪与阶段矩阵" subtitle={`${regimeCode} · ${phaseLabel}`} extra={<span className="note">阈值：涨停 {fmt.int(stats.limit_up)} / 炸板 {fmt.int(stats.broken)} / 最高 {fmt.int(stats.max_board)} 板</span>}>
          <div className="grid" style={{ gridTemplateColumns: '170px minmax(0,1fr)', gap: 14 }}>
            <Chart option={gaugeOption(sentimentScore, phaseLabel)} height={168} />
            <div className="col" style={{ gap: 8 }}>
              <div className="stat-row" style={{ gridTemplateColumns: 'repeat(4, minmax(0,1fr))' }}>
                <div><div className="stat-label">上涨 / 下跌</div><div className="stat-value" style={{ fontSize: 16 }}><span className="up">{fmt.int(stats.up)}</span> <span className="dim">/</span> <span className="down">{fmt.int(stats.down)}</span></div></div>
                <div><div className="stat-label">涨停 / 跌停</div><div className="stat-value" style={{ fontSize: 16 }}><span className="up">{fmt.int(stats.limit_up)}</span> <span className="dim">/</span> <span className="down">{fmt.int(stats.limit_down)}</span></div></div>
                <div><div className="stat-label">炸板率</div><div className="stat-value" style={{ fontSize: 16 }}>{fmt.num(stats.broken_rate, 1)}%</div></div>
                <div><div className="stat-label">成交额</div><div className="stat-value" style={{ fontSize: 16 }}>{fmt.amount(stats.total_amount)}</div></div>
              </div>
              <div className="matrix">
                {REGIME_ORDER.map((k) => {
                  const active = k === regimeCode
                  return (
                    <div key={k} className={`matrix-cell ${active ? 'active' : ''}`}>
                      <b>{REGIME_LABEL[k]}</b>
                      <small>{k}</small>
                      {active && <small>当前阶段</small>}
                    </div>
                  )
                })}
              </div>
              <div className="note">触发原因：{(sentiment.reasons || []).join('；') || '—'}。阶段矩阵决定核心/观察名额与风险乘数（退潮/冰点核心上限为 0），详见「热门个股策略 → 策略说明」。</div>
            </div>
          </div>
        </Panel>

        <Panel title="数据质量与核验" subtitle={`降级等级 ${d?.data_quality?.degradation || 'D0'}`}
          extra={<Link to="/ops/settings" className="btn btn-xs btn-ghost">核验规则</Link>}>
          <div className="col" style={{ gap: 10 }}>
            <div>
              <div className="between small"><span className="muted">数据完整度</span><span className="num bold">{fmt.num(d?.data_quality?.completeness, 1)}%</span></div>
              <div className="progress mt8"><div style={{ width: `${Math.min(100, d?.data_quality?.completeness || 0)}%` }} /></div>
            </div>
            <div className="grid g4" style={{ gap: 8 }}>
              {[
                ['已验证', d?.data_quality?.verified, 'okc'], ['单源', d?.data_quality?.single_source, 'blue'],
                ['冲突', d?.data_quality?.conflict, 'dangerc'], ['停牌/缺失', d?.data_quality?.suspended, 'muted'],
              ].map(([label, val, cls]) => (
                <div key={label} style={{ background: '#0c1320', border: '1px solid var(--line)', borderRadius: 6, padding: '6px 8px' }}>
                  <div className="xsmall muted">{label}</div>
                  <div className={`num bold ${cls}`} style={{ fontSize: 17 }}>{fmt.int(val ?? 0)}</div>
                </div>
              ))}
            </div>
            <div className="note">核验口径：主源 A（Tushare MCP / 内置演示主源）权威，辅源 B（腾讯行情 / 演示辅源）交叉验证；价格容差 max(0.01 元, 0.05%)、涨跌幅 max(0.2pp, 5%)、成交额 max(1 元, 1%)。冲突不取平均、不静默覆盖，相关标的不进入榜单。</div>
            <div className="pill-row">
              <span className="chip static"><span className="vbadge v-ok">已验证</span>双源一致</span>
              <span className="chip static"><span className="vbadge v-single">单源</span>仅一源可用</span>
              <span className="chip static"><span className="vbadge v-conflict">冲突</span>超容差已隔离</span>
              <span className="chip static"><span className="vbadge v-stale">过期</span>超时未更新</span>
            </div>
          </div>
        </Panel>
      </div>

      {/* 板块热力图 + 连板/告警 */}
      <div className="grid g-3-2">
        <Panel title="板块热力图" subtitle={`${sectors.length} 个板块 · 按涨跌幅着色`} extra={<Link to="/intraday-linkage" className="btn btn-xs btn-ghost"><Activity size={11} />分时联动</Link>}>
          <div className="heat-grid">
            {sectors.map((s) => {
              const p = s.pct_chg || 0
              const intensity = Math.min(1, Math.abs(p) / maxAbs)
              const bg = p >= 0 ? `rgba(245, 69, 92, ${0.12 + intensity * 0.62})` : `rgba(31, 192, 138, ${0.12 + intensity * 0.62})`
              return (
                <div key={s.code} className="heat-cell" style={{ background: bg }} onClick={() => nav('/boards/' + s.code)} title={`${s.name}：涨停 ${s.limit_up_count} 家，龙头 ${s.leader_name || '—'}`}>
                  <div className="between">
                    <span className="h-name">{s.name}</span>
                    <span className="badge" style={{ background: 'rgba(0,0,0,0.25)', borderColor: 'transparent', fontSize: 10 }}>{s.type === 'concept' ? '概念' : '行业'}{s.status === 'single_source' ? '·单源' : ''}</span>
                  </div>
                  <div>
                    <div className="h-pct">{fmt.pct(p)}</div>
                    <div className="h-sub"><span>涨停 {s.limit_up_count}</span><span>龙头 {s.leader_name || '—'}</span></div>
                  </div>
                </div>
              )
            })}
          </div>
        </Panel>

        <div className="col" style={{ gap: 12 }}>
          <Panel title="连板梯队摘要" subtitle={`最高 ${ladder.max_board || 0} 板`} extra={<Link to="/limit-ladder" className="btn btn-xs btn-ghost">完整梯队</Link>}>
            <div className="row wrap" style={{ gap: 8 }}>
              {(ladder.levels || []).slice().reverse().map((lv) => (
                <Link key={lv.height} to="/limit-ladder" className="stat clickable" style={{ flex: '1 1 84px', padding: '8px 10px', textDecoration: 'none' }}>
                  <div className="stat-label">{lv.height} 连板</div>
                  <div className="stat-value" style={{ fontSize: 19, color: lv.height >= 4 ? '#ff8a97' : '#e7eef8' }}>{lv.count}<span className="small muted" style={{ fontWeight: 400 }}> 家</span></div>
                </Link>
              ))}
            </div>
          </Panel>
          <Panel title="系统告警" subtitle={`${alerts.length} 条活跃`} extra={<Link to="/alerts" className="btn btn-xs btn-ghost"><Bell size={11} />异动中心</Link>}>
            {alerts.length === 0 ? <div className="note">当前无活跃告警。</div> : (
              <ul className="list-plain">
                {alerts.slice(0, 4).map((a) => (
                  <li key={a.id}>
                    <div className="row" style={{ alignItems: 'flex-start' }}>
                      <Badge tone={a.level === 'P0' ? 'red' : a.level === 'P1' ? 'amber' : 'blue'}>{a.level}</Badge>
                      <div className="grow">
                        <div className="bold">{a.title}</div>
                        <div className="note">{a.message}</div>
                      </div>
                      {a.link && <Link to={a.link} className="btn btn-xs">查看</Link>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      </div>

      {/* 榜单 + 资讯/日报 */}
      <div className="grid g-2-3">
        <Panel title="实时榜单" subtitle="点击行进入个股详情；数据核验状态见个股页" pad={false}
          extra={<Tabs tabs={RANK_TABS} value={tab} onChange={setTab} />}>
          <div className="tbl-wrap" style={{ maxHeight: 420 }}>
            <table className="tbl">
              <thead><tr><th style={{ width: 28 }}>#</th><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th className="r">成交额</th><th className="r">换手</th><th className="r">量比</th><th className="r">涨速</th></tr></thead>
              <tbody>
                {(d?.rankings?.[tab] || []).map((r, i) => (
                  <tr key={r.code} className="clickable" onClick={() => nav('/stocks/' + r.code)}>
                    <td className="dim num">{i + 1}</td>
                    <td><div className="name-cell"><span>{r.name}</span><small>{r.code}</small></div></td>
                    <td className="r num">{fmt.num(r.price)}</td>
                    <td className="r"><Pct value={r.pct_chg} bold /></td>
                    <td className="r num">{fmt.amount(r.amount)}</td>
                    <td className="r num">{fmt.num(r.turnover, 1)}%</td>
                    <td className="r num">{fmt.num(r.volume_ratio, 2)}</td>
                    <td className="r num">{fmt.num(r.speed, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        <div className="col" style={{ gap: 12 }}>
          <Panel title="AI 复盘日报" subtitle={brief?.meta ? `${brief.meta.label || 'AI 生成'} · ${brief.meta.provider || ''}` : ''}
            extra={<button className="btn btn-xs btn-blue" disabled={briefBusy} onClick={genBrief}>{briefBusy ? <Spinner size={11} /> : <Sparkles size={11} />}重新生成</button>}>
            {brief?.data ? (
              <div className="col" style={{ gap: 8 }}>
                <div className="bold" style={{ fontSize: 13.5, lineHeight: 1.5 }}>{brief.data.headline}</div>
                <div className="small" style={{ color: '#c3d0e4', lineHeight: 1.7 }}>{brief.data.market_summary}</div>
                <div className="grid g2" style={{ gap: 8 }}>
                  <div><div className="xsmall muted mb8">强势板块</div><div className="pill-row">{brief.data.hot_sectors.map((x) => <span key={x} className="badge badge-red">{x}</span>)}</div></div>
                  <div><div className="xsmall muted mb8">风险提示</div><ul className="list-plain">{brief.data.risk_alerts.map((x) => <li key={x} className="xsmall" style={{ padding: '2px 0' }}>{x}</li>)}</ul></div>
                </div>
                <div><div className="xsmall muted mb8">重点跟踪</div>{brief.data.watch_points.map((x) => <div key={x} className="small" style={{ padding: '2px 0' }}>· {x}</div>)}</div>
                <div className="note">{brief.data.strategy_note} {brief.meta?.degraded && <span className="warnc">（已降级：{brief.meta.label}）</span>}</div>
              </div>
            ) : <div className="note">暂无日报，点击「重新生成」由 AI 网关基于当前统计生成（无密钥时走演示 Mock / 规则模板降级）。</div>}
          </Panel>
          <Panel title="财经资讯与因果链" subtitle={`${d?.news_count ?? (d?.news || []).length} 条资讯`} extra={<Link to="/news-chains" className="btn btn-xs btn-ghost"><Newspaper size={11} />全部资讯</Link>} pad={false}>
            <div className="tbl-wrap" style={{ maxHeight: 250 }}>
              <table className="tbl compact">
                <tbody>
                  {(d?.news || []).slice(0, 8).map((n) => {
                    const st = NEWS_STATUS[n.status] || [n.status, 'v-single']
                    return (
                      <tr key={n.id} className="clickable" onClick={() => nav('/news-chains?news=' + n.id)}>
                        <td style={{ width: 46 }} className="dim num">{fmt.hm(n.published_at)}</td>
                        <td><div>{n.title}</div><div className="entity-meta mt8" style={{ marginTop: 3 }}><span>{n.source}</span><span className={`vbadge ${st[1]}`}>{st[0]}</span>{n.importance >= 4 && <span className="badge badge-gold">重要度 {n.importance}</span>}</div></td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
      </div>

      <Panel title="自选与跟踪" subtitle="自选股在演示模式实时刷新；可在个股页添加/移除" extra={<Link to="/strategies/hot-stocks" className="btn btn-xs"><TrendingUp size={11} />观察池</Link>}>
        {(d?.watchlist || []).length === 0 ? <div className="note">暂无自选股，请在个股详情页点击「加自选」。</div> : (
          <div className="row wrap" style={{ gap: 8 }}>
            {(d?.watchlist || []).map((w) => (
              <Link key={w.code} to={'/stocks/' + w.code} className="stat clickable" style={{ flex: '1 1 150px', padding: '8px 10px', textDecoration: 'none' }}>
                <div className="between"><span className="bold">{w.name}</span><Star size={12} color="#f0b90b" fill="#f0b90b" /></div>
                <div className="row" style={{ marginTop: 4, justifyContent: 'space-between' }}>
                  <span className="num">{fmt.num(w.price)}</span><Pct value={w.pct_chg} />
                </div>
                <div className="xsmall dim" style={{ marginTop: 2 }}>{w.code} · {w.limit_state === 'sealed' ? '封住涨停' : w.limit_state === 'broken' ? '炸板' : w.limit_state === 'limit_down' ? '跌停' : '正常交易'}</div>
              </Link>
            ))}
          </div>
        )}
      </Panel>
    </div>
  )
}
