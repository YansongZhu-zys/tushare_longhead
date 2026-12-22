import React, { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Activity, Plus, X } from 'lucide-react'
import { fmt, useApi } from '../lib/api'
import { Chart, Panel, Loading, ErrorBox, Tabs, AXIS, TOOLTIP, Empty, Badge, Pct } from '../lib/ui'

const COLORS = ['#f0b90b', '#3d8bff', '#f5455c', '#1fc08a']
const TYPE_ORDER = ['stock', 'sector', 'index']

export default function IntradayLinkage() {
  const { data: metaData, loading, error, reload } = useApi('/intraday-linkage')
  const [sp, setSp] = useSearchParams()
  const [main, setMain] = useState(sp.get('main') || '')
  const [compares, setCompares] = useState(() => (sp.get('compares') || '').split(',').filter(Boolean).slice(0, 3))
  const [addType, setAddType] = useState('sector')
  const [result, setResult] = useState(null)
  const [rLoading, setRLoading] = useState(false)
  const [rErr, setRErr] = useState('')
  const [tab, setTab] = useState('chart')
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    if (!main && metaData?.presets?.length) {
      const p = metaData.presets[0]
      setMain(p.main); setCompares((p.compares || []).slice(0, 3))
    }
  }, [metaData])

  useEffect(() => {
    if (!main || !compares.length) { setResult(null); return }
    let stop = false
    setRLoading(true); setRErr('')
    const qs = new URLSearchParams({ main, compares: compares.join(',') })
    const url = '/intraday-linkage/compute?' + qs.toString()
    import('../lib/api').then(({ api }) => api(url)).then((d) => { if (!stop) setResult(d) }).catch((e) => { if (!stop) setRErr(e.message) }).finally(() => { if (!stop) setRLoading(false) })
    setSp({ main, compares: compares.join(',') }, { replace: true })
    return () => { stop = true }
  }, [main, compares.join(','), nonce])

  const entities = metaData?.entities || []
  const byKey = useMemo(() => Object.fromEntries(entities.map((e) => [e.key, e])), [entities])
  const grouped = useMemo(() => TYPE_ORDER.map((t) => ({ type: t, label: { stock: '个股', sector: '板块', index: '指数' }[t], items: entities.filter((e) => e.type === t) })), [entities])
  const mainEnt = byKey[main]

  const applyPreset = (p) => { setMain(p.main); setCompares((p.compares || []).slice(0, 3)) }
  const addCompare = (key) => { if (!key || key === main || compares.includes(key) || compares.length >= 3) return; setCompares([...compares, key]) }

  const chartOpt = useMemo(() => {
    if (!result?.main || !result?.available) return null
    const m = result.main
    const times = (m.series || []).map((x) => x.time)
    const all = [m, ...(result.compares || [])]
    return {
      animation: false,
      color: COLORS,
      tooltip: { ...TOOLTIP, valueFormatter: (v) => (v === null || v === undefined ? '—' : fmt.pct(v)) },
      legend: { top: 0, textStyle: { color: '#c4d1e6', fontSize: 11 }, icon: 'roundRect', itemWidth: 12, itemHeight: 4 },
      grid: { left: 50, right: 56, top: 32, bottom: 28 },
      xAxis: { type: 'category', data: times, boundaryGap: false, ...AXIS, splitLine: { show: false }, axisLabel: { ...AXIS.axisLabel, interval: Math.max(1, Math.floor(times.length / 7)) } },
      yAxis: { type: 'value', ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v) => `${v}%` }, axisPointer: { label: { formatter: (p) => fmt.pct(p.value) } } },
      series: all.map((e, i) => ({
        name: e.name + (i === 0 ? '（主标的）' : ''),
        type: 'line', data: (e.series || []).map((x) => x.pct_chg), showSymbol: false, connectNulls: false,
        lineStyle: { width: i === 0 ? 2.2 : 1.6, color: COLORS[i % COLORS.length] }, itemStyle: { color: COLORS[i % COLORS.length] },
        emphasis: { focus: 'series' },
      })),
    }
  }, [result])

  if (loading && !metaData) return <Loading height={300} text="加载分时联动…" />
  if (error && !metaData) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>
  const cov = result?.coverage || {}

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">分时联动 <span className="badge badge-blue">{metaData?.trade_date}</span>{metaData?.mode === 'live' && <span className="badge badge-amber">真实模式 · 分时待接入</span>}</div>
          <div className="page-sub">{metaData?.coverage_note || '对比主标的与板块/指数/跟随股的分时走势，计算相关性、领先滞后与背离区间。'} {metaData?.data_note}</div>
        </div>
      </div>

      {metaData?.available === false || metaData?.mode === 'live' ? (
        <Panel title="分时联动数据说明">
          <div className="callout warn">真实模式暂未接入分钟级行情：Tushare MCP 提供日频数据，腾讯快照仅覆盖实时价格。分时联动保留在演示模式中展示（零凭证可复现）。</div>
        </Panel>
      ) : (
        <>
          <Panel title="预设场景" subtitle="一键加载典型联动组合">
            <div className="row wrap" style={{ gap: 8 }}>
              {(metaData?.presets || []).map((p) => (
                <button key={p.id} className={`chip ${main === p.main && (p.compares || []).slice(0, 3).join(',') === compares.join(',') ? 'active' : ''}`} onClick={() => applyPreset(p)} title={p.note}>
                  <Activity size={11} />{p.label}
                </button>
              ))}
            </div>
          </Panel>

          <Panel title="选择主标的与对照标的（最多 3 个对照）" extra={<span className="note">主标的 1 个 + 对照 ≤ 3 个</span>}>
            <div className="col" style={{ gap: 10 }}>
              <div className="row wrap" style={{ gap: 10 }}>
                <div className="row" style={{ gap: 6 }}>
                  <span className="badge badge-gold">主标的</span>
                  <select value={main} onChange={(e) => { const v = e.target.value; setMain(v); setCompares((cs) => cs.filter((c) => c !== v)) }} style={{ width: 280 }}>
                    {grouped.map((g) => (
                      <optgroup key={g.type} label={g.label}>{g.items.map((e) => <option key={e.key} value={e.key}>{e.name}（{e.code}）</option>)}</optgroup>
                    ))}
                  </select>
                </div>
                <div className="row" style={{ gap: 6 }}>
                  <span className="badge badge-blue">添加对照</span>
                  <select value="" onChange={(e) => { addCompare(e.target.value); e.target.value = '' }} style={{ width: 280 }} disabled={compares.length >= 3}>
                    <option value="">{compares.length >= 3 ? '已达 3 个上限' : '选择板块 / 指数 / 个股…'}</option>
                    {grouped.map((g) => (
                      <optgroup key={g.type} label={g.label}>{g.items.filter((e) => e.key !== main && !compares.includes(e.key)).map((e) => <option key={e.key} value={e.key}>{e.name}（{e.code}）</option>)}</optgroup>
                    ))}
                  </select>
                </div>
              </div>
              <div className="row wrap" style={{ gap: 6 }}>
                {mainEnt && <span className="chip active static" style={{ borderColor: COLORS[0], color: COLORS[0] }}><Activity size={11} />{mainEnt.name} · 主标的</span>}
                {compares.map((k, i) => {
                  const e = byKey[k]
                  return (
                    <span key={k} className="chip static" style={{ borderColor: COLORS[(i + 1) % COLORS.length], color: COLORS[(i + 1) % COLORS.length] }}>
                      {e?.name || k}
                      <button className="icon-btn" style={{ padding: 0, color: 'inherit' }} onClick={() => setCompares(compares.filter((c) => c !== k))}><X size={11} /></button>
                    </span>
                  )
                })}
                {compares.length === 0 && <span className="note">请至少添加 1 个对照标的以计算分时联动。</span>}
              </div>
            </div>
          </Panel>

          {rErr && <ErrorBox error={rErr} onRetry={() => setNonce((n) => n + 1)} />}
          {rLoading && !result && <Loading height={200} text="计算分时联动…" />}

          {result && !result.available && <Panel title="分时联动"><div className="callout warn">所选标的缺少足够分时数据，无法计算联动。</div></Panel>}

          {result?.available && (
            <>
              <div className="grid g4">
                {(result.stats || []).map((s, i) => (
                  <div key={s.key} className="stat">
                    <div className="stat-label"><i style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: COLORS[(i + 1) % COLORS.length], marginRight: 4 }} />{s.name} <span className="dim">· {s.type === 'sector' ? '板块' : s.type === 'index' ? '指数' : '个股'}</span></div>
                    <div className="stat-value" style={{ fontSize: 18 }}>联动强度 {fmt.num(s.linkage_strength, 0)}</div>
                    <div className="stat-sub">相关性 {fmt.num(s.corr, 2)} · 收益相关 {fmt.num(s.return_corr, 2)}</div>
                    <div className="stat-sub">{s.lead_lag_label || '同步'} · 平均偏离 {fmt.sign(s.avg_spread, 2)}pp</div>
                  </div>
                ))}
              </div>

              <Tabs tabs={[{ key: 'chart', label: '分时叠加' }, { key: 'stats', label: '联动指标' }, { key: 'divergence', label: '背离时间线', count: (result.divergence || []).length }, { key: 'quality', label: '覆盖率与缺口' }]} value={tab} onChange={setTab} />

              {tab === 'chart' && (
                <Panel title="分时涨跌幅叠加（%）" subtitle={`${result.trade_date} · 09:30–11:30 / 13:01–15:00`}
                  extra={<a className="btn btn-xs" href={'/stocks/' + (mainEnt?.type === 'stock' ? mainEnt.code : '')} style={{ display: mainEnt?.type === 'stock' ? 'inline-flex' : 'none' }}>进入主标的详情</a>}>
                  {chartOpt ? <Chart option={chartOpt} height={380} /> : <Empty text="暂无分时序列" />}
                  <div className="note mt8">{result.caveat}</div>
                </Panel>
              )}

              {tab === 'stats' && (
                <Panel pad={false} title="联动指标明细">
                  <div className="tbl-wrap">
                    <table className="tbl">
                      <thead><tr><th>对照标的</th><th>类型</th><th className="r">价格相关性</th><th className="r">收益率相关性</th><th>领先/滞后</th><th className="r">领先滞后相关</th><th className="r">联动强度</th><th className="r">平均偏离(pp)</th><th className="r">重叠点数</th><th className="r">覆盖率</th><th>解读</th></tr></thead>
                      <tbody>
                        {(result.stats || []).map((s) => (
                          <tr key={s.key}>
                            <td className="bold">{s.name}</td>
                            <td><Badge tone={s.type === 'sector' ? 'gold' : s.type === 'index' ? 'blue' : 'red'}>{s.type === 'sector' ? '板块' : s.type === 'index' ? '指数' : '个股'}</Badge></td>
                            <td className="r num">{fmt.num(s.corr, 2)}</td>
                            <td className="r num">{fmt.num(s.return_corr, 2)}</td>
                            <td><span className="badge badge-muted">{s.lead_lag_label}</span></td>
                            <td className="r num">{fmt.num(s.lead_lag_corr, 2)}</td>
                            <td className="r num bold">{fmt.num(s.linkage_strength, 0)}</td>
                            <td className={`r num ${fmt.pctClass(s.avg_spread)}`}>{fmt.sign(s.avg_spread, 2)}</td>
                            <td className="r num">{s.overlap_points}</td>
                            <td className="r num">{fmt.num((s.coverage ?? 0) * 100, 0)}%</td>
                            <td className="small muted">{s.summary}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="panel-body"><div className="note">相关性使用价格序列皮尔逊相关；领先滞后在 ±15 分钟窗口内寻找最大相关；联动强度为相关性绝对值与波动共振的合成 0–100 指标。统计相关不等于因果，不能单独作为交易依据。</div></div>
                </Panel>
              )}

              {tab === 'divergence' && (
                <Panel title="背离时间线" subtitle="主标的与对照标的分时涨跌幅差超过 ±2pp 的区间聚合">
                  {(result.divergence || []).length === 0 ? <Empty text="未检测到显著背离区间" /> : (
                    <ul className="timeline">
                      {(result.divergence || []).map((dv, i) => (
                        <li key={dv.key + i} className={dv.avg_spread > 0 ? 'danger' : 'ok'}>
                          <span className="t-time">{dv.start} – {dv.end}</span>
                          <b>{dv.compare}</b>：{dv.desc}
                          <div className="note">持续 {dv.minutes} 分钟 · 平均偏离 {fmt.sign(dv.avg_spread, 2)}pp · 主标的 {fmt.pct(dv.main_pct)} / 对照 {fmt.pct(dv.compare_pct)}</div>
                        </li>
                      ))}
                    </ul>
                  )}
                  {result.summary?.length > 0 && <div className="callout mt8 small">{result.summary.join('；')}</div>}
                </Panel>
              )}

              {tab === 'quality' && (
                <Panel title="数据覆盖率与缺口">
                  <div className="stat-row" style={{ gridTemplateColumns: 'repeat(6, minmax(0,1fr))' }}>
                    <div className="stat"><div className="stat-label">应有分钟数</div><div className="stat-value" style={{ fontSize: 18 }}>{cov.total_minutes ?? '—'}</div></div>
                    <div className="stat"><div className="stat-label">主标的有效点</div><div className="stat-value" style={{ fontSize: 18 }}>{cov.main_valid_points ?? '—'} / {cov.main_points ?? '—'}</div></div>
                    <div className="stat"><div className="stat-label">缺失分钟</div><div className="stat-value warnc" style={{ fontSize: 18 }}>{cov.missing_minutes ?? 0}</div></div>
                    <div className="stat"><div className="stat-label">冲突分钟</div><div className="stat-value dangerc" style={{ fontSize: 18 }}>{cov.conflict_minutes ?? 0}</div></div>
                    <div className="stat"><div className="stat-label">对照缺失重叠</div><div className="stat-value" style={{ fontSize: 18 }}>{cov.compare_missing_overlap ?? 0}</div></div>
                    <div className="stat"><div className="stat-label">缺失区间</div><div className="stat-value" style={{ fontSize: 18 }}>{(cov.missing_ranges || []).length}</div></div>
                  </div>
                  {(cov.missing_ranges || []).length > 0 && (
                    <div className="mt12">
                      <div className="bold mb8">缺失区间列表</div>
                      <div className="pill-row">{cov.missing_ranges.map((r, i) => <span key={i} className="badge badge-amber">{r.start} – {r.end}</span>)}</div>
                    </div>
                  )}
                  <div className="note mt8">{metaData?.coverage_note} 缺口与冲突时点在计算相关系数时按 NaN 处理（不插值），重叠点数不足 30 个时点不输出联动结论。</div>
                </Panel>
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
