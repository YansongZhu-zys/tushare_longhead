import React, { useMemo } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, RefreshCw } from 'lucide-react'
import { fmt, useApi } from '../lib/api'
import { Chart, Panel, Loading, ErrorBox, VerifyBadge, Pct, AXIS, TOOLTIP } from '../lib/ui'

export function minuteOption(bars, prevClose, { name = '价格', avg = true } = {}) {
  const times = bars.map((b) => b.time)
  const prices = bars.map((b) => b.price)
  const avgs = bars.map((b) => b.avg_price)
  const last = prices[prices.length - 1]
  const color = last >= prevClose ? '#f5455c' : '#1fc08a'
  const min = Math.min(...prices, ...(avg ? avgs : []), prevClose) * 0.998
  const max = Math.max(...prices, ...(avg ? avgs : []), prevClose) * 1.002
  return {
    animation: false,
    tooltip: { ...TOOLTIP, formatter: (ps) => {
      const p = ps[0]
      const b = bars[p.dataIndex]
      return `<b>${b.time}</b><br/>价格：${fmt.num(b.price)}<br/>均价：${fmt.num(b.avg_price)}<br/>涨跌幅：${fmt.pct(b.pct_chg ?? ((b.price / prevClose - 1) * 100))}${b.volume ? `<br/>成交量：${fmt.amount(b.volume)}` : ''}`
    } },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: { left: 54, right: 56, top: 16, bottom: 28 },
    xAxis: { type: 'category', data: times, ...AXIS, splitLine: { show: false }, boundaryGap: false, axisLabel: { ...AXIS.axisLabel, interval: Math.max(1, Math.floor(times.length / 6)) } },
    yAxis: { type: 'value', scale: true, min, max, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => fmt.num(v, 2) } },
    series: [
      { name, type: 'line', data: prices, showSymbol: false, lineStyle: { width: 1.6, color }, itemStyle: { color },
        areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: (last >= prevClose ? 'rgba(245,69,92,0.22)' : 'rgba(31,192,138,0.22)') }, { offset: 1, color: 'rgba(20,30,48,0.02)' }] } },
        markLine: prevClose ? { symbol: 'none', silent: true, lineStyle: { color: '#607190', type: 'dashed', width: 1 }, label: { color: '#8b9bb4', fontSize: 10, formatter: `昨收 ${fmt.num(prevClose)}` }, data: [{ yAxis: prevClose }] } : undefined },
      ...(avg ? [{ name: '均价', type: 'line', data: avgs, showSymbol: false, lineStyle: { width: 1.1, color: '#f0b90b', opacity: 0.9 }, itemStyle: { color: '#f0b90b' } }] : []),
    ],
  }
}

export function ValidationsTable({ rows, compact = false }) {
  if (!rows || !rows.length) return <div className="note">当前数据点为单源或演示合成口径，无逐字段双源核验记录。</div>
  return (
    <div className="tbl-wrap">
      <table className={`tbl ${compact ? 'compact' : ''}`}>
        <thead><tr><th>字段</th><th className="r">主源 A</th><th className="r">辅源 B</th><th className="r">采用值</th><th className="r">差异</th><th>状态</th><th>容差</th></tr></thead>
        <tbody>
          {rows.map((v, i) => (
            <tr key={v.field + i}>
              <td><div className="name-cell"><span>{ { price: '价格', pct_chg: '涨跌幅%', amount: '成交额', volume: '成交量' }[v.field] || v.field }</span><small>{v.source_a} ↔ {v.source_b}</small></div></td>
              <td className="r num">{v.field === 'amount' ? fmt.amount(v.value_a) : fmt.num(v.value_a, v.field === 'pct_chg' ? 3 : 2)}</td>
              <td className="r num">{v.field === 'amount' ? fmt.amount(v.value_b) : fmt.num(v.value_b, v.field === 'pct_chg' ? 3 : 2)}</td>
              <td className="r num bold">{v.field === 'amount' ? fmt.amount(v.value_used) : fmt.num(v.value_used, v.field === 'pct_chg' ? 3 : 2)}</td>
              <td className="r num">{v.diff === undefined || v.diff === null ? '—' : (v.field === 'amount' ? fmt.amount(Math.abs(v.diff)) : fmt.num(Math.abs(v.diff), 3))}</td>
              <td><VerifyBadge status={v.status} /><div className="xsmall dim">{v.note || ''}</div></td>
              <td className="xsmall muted">{v.tolerance || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function IndexDetail() {
  const { code } = useParams()
  const nav = useNavigate()
  const { data, loading, error, reload } = useApi('/indices/' + encodeURIComponent(code))

  const opt = useMemo(() => (data?.minute_bars?.length ? minuteOption(data.minute_bars, data.index?.prev_close, { name: data.index?.name }) : null), [data])
  const fiveOpt = useMemo(() => {
    const f = data?.five_day || []
    if (!f.length) return null
    return {
      animation: false, grid: { left: 50, right: 12, top: 12, bottom: 22 }, tooltip: TOOLTIP,
      xAxis: { type: 'category', data: f.map((x) => x.date), ...AXIS, splitLine: { show: false } },
      yAxis: { type: 'value', scale: true, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => fmt.num(v, 0) } },
      series: [{ type: 'line', data: f.map((x) => x.close), smooth: true, showSymbol: true, symbolSize: 5, lineStyle: { color: '#f0b90b', width: 2 }, itemStyle: { color: '#f0b90b' } }],
    }
  }, [data])

  if (loading && !data) return <Loading height={300} text="加载指数详情…" />
  if (error && !data) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>
  const idx = data.index || {}
  const cls = fmt.pctClass(idx.pct_chg)
  const b = data.breadth || {}

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">
            <button className="btn btn-sm btn-ghost" onClick={() => nav(-1)}><ArrowLeft size={13} />返回</button>
            {idx.name} <span className="dim mono small">{idx.code}</span>
            <VerifyBadge status={idx.status} />
            {data.data_note && <span className="badge badge-blue">真实模式</span>}
          </div>
          <div className="page-sub">指数详情 · 分时走势、市场宽度、相关板块与事件时间线 · 数据截至 {fmt.time(idx.as_of || data.as_of)}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">最新点位</div><div className={`stat-value ${cls}`}>{fmt.num(idx.price)}</div><div className="stat-sub"><Pct value={idx.pct_chg} bold /> <span className="dim">({fmt.sign(idx.change, 2)})</span></div></div>
        <div className="stat"><div className="stat-label">今开</div><div className="stat-value" style={{ fontSize: 18 }}>{fmt.num(idx.open)}</div></div>
        <div className="stat"><div className="stat-label">最高</div><div className="stat-value up" style={{ fontSize: 18 }}>{fmt.num(idx.high)}</div></div>
        <div className="stat"><div className="stat-label">最低</div><div className="stat-value down" style={{ fontSize: 18 }}>{fmt.num(idx.low)}</div></div>
        <div className="stat"><div className="stat-label">昨收</div><div className="stat-value" style={{ fontSize: 18 }}>{fmt.num(idx.prev_close)}</div></div>
        <div className="stat"><div className="stat-label">成交额</div><div className="stat-value" style={{ fontSize: 18 }}>{fmt.amount(idx.amount)}</div></div>
        <div className="stat"><div className="stat-label">振幅</div><div className="stat-value" style={{ fontSize: 18 }}>{fmt.num(idx.amplitude, 2)}%</div></div>
      </div>

      <div className="grid g-3-2">
        <Panel title={`分时走势 · ${idx.name}`} subtitle={`${data.minute_bars?.length || 0} 个时点（09:30–11:30 / 13:01–15:00）`}
          extra={<div className="legend"><span><i style={{ background: cls === 'up' ? '#f5455c' : '#1fc08a' }} />价格</span><span><i style={{ background: '#f0b90b' }} />均价</span></div>}>
          {opt ? <Chart option={opt} height={310} /> : <div className="note">该指数暂无分时数据（真实模式下指数分时待接入）。</div>}
        </Panel>
        <div className="col" style={{ gap: 12 }}>
          <Panel title="市场宽度" subtitle="全市场涨跌与涨跌停统计">
            <div className="grid g3" style={{ gap: 8 }}>
              <div><div className="xsmall muted">上涨 / 下跌</div><div className="num bold" style={{ fontSize: 18 }}><span className="up">{b.up ?? '—'}</span> <span className="dim">/</span> <span className="down">{b.down ?? '—'}</span></div></div>
              <div><div className="xsmall muted">涨停 / 跌停</div><div className="num bold" style={{ fontSize: 18 }}><span className="up">{b.limit_up ?? '—'}</span> <span className="dim">/</span> <span className="down">{b.limit_down ?? '—'}</span></div></div>
              <div><div className="xsmall muted">炸板率</div><div className="num bold" style={{ fontSize: 18 }}>{fmt.num(b.broken_rate, 1)}%</div></div>
              <div><div className="xsmall muted">最高连板</div><div className="num bold" style={{ fontSize: 18 }}>{b.max_board ?? '—'} 板</div></div>
              <div><div className="xsmall muted">赚钱效应</div><div className="num bold" style={{ fontSize: 18 }}>{fmt.num((b.up_ratio || 0) * 100, 1)}%</div></div>
              <div><div className="xsmall muted">主要指数均值</div><div className={`num bold ${fmt.pctClass(b.avg_index_pct)}`} style={{ fontSize: 18 }}>{fmt.pct(b.avg_index_pct)}</div></div>
            </div>
          </Panel>
          <Panel title="近五日走势">
            {fiveOpt ? <Chart option={fiveOpt} height={150} /> : <div className="note">暂无五日数据。</div>}
          </Panel>
          <Panel title="相关强势板块" extra={<Link to="/overview" className="btn btn-xs btn-ghost">返回热力图</Link>}>
            {(data.related_sectors || []).length === 0 ? <div className="note">暂无关联板块。</div> : (
              <div className="pill-row">
                {(data.related_sectors || []).map((s) => (
                  <Link key={s.code} to={'/boards/' + s.code} className="chip"><span>{s.name}</span><span className={`num ${fmt.pctClass(s.pct_chg)}`}>{fmt.pct(s.pct_chg)}</span><span className="dim">涨停 {s.limit_up_count}</span></Link>
                ))}
              </div>
            )}
          </Panel>
        </div>
      </div>

      <div className="grid g2">
        <Panel title="相关事件时间线" subtitle="重要资讯按时间排序（与因果链联动）">
          {(data.events || []).length === 0 ? <div className="note">暂无事件。</div> : (
            <ul className="timeline">
              {(data.events || []).map((e) => (
                <li key={e.id} className={e.status === 'fact_conflict' ? 'danger' : e.status === 'confirmed' ? 'ok' : ''}>
                  <span className="t-time">{e.time}</span>
                  <Link to={'/news-chains?news=' + e.id} style={{ color: '#dbe5f5' }}>{e.title}</Link>
                  <div className="entity-meta" style={{ marginTop: 3 }}><span>{e.source}</span><span className="badge badge-muted">{e.type}</span>{e.status === 'confirmed' ? <span className="vbadge v-ok">已核验</span> : e.status === 'pending' ? <span className="vbadge v-prov">待确认</span> : <span className="vbadge v-conflict">{e.status}</span>}</div>
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="双源核验记录" subtitle="主源 A vs 辅源 B 逐字段对比">
          <ValidationsTable rows={data.validations} />
          <div className="note mt8">核验状态机：verified / single_source / conflict / stale / missing / corrected。主源 A 权威；冲突不取平均、不静默覆盖，并以独立告警提示。</div>
        </Panel>
      </div>
    </div>
  )
}
