import React, { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { LayoutGrid, List, RefreshCw } from 'lucide-react'
import { fmt, useApi } from '../lib/api'
import { Panel, Loading, ErrorBox, Tabs, Pct, VerifyBadge, Badge, Empty } from '../lib/ui'

function StockCard({ s, nav }) {
  const cls = fmt.pctClass(s.pct_chg)
  return (
    <div className="chain-card" style={{ padding: '8px 10px' }} onClick={() => nav('/stocks/' + s.code)}>
      <div className="between"><span className="bold">{s.name}</span><span className="dim mono xsmall">{s.code}</span></div>
      <div className="row between" style={{ marginTop: 3 }}>
        <span className={`num ${cls}`}>{fmt.num(s.price)}</span>
        <Pct value={s.pct_chg} />
      </div>
      <div className="entity-meta" style={{ marginTop: 4 }}>
        <span>{s.sector_name || '—'}</span>
        {s.first_limit_time && <span>首封 {s.first_limit_time}</span>}
        {(s.open_times || 0) > 0 && <span className="warnc">开板 {s.open_times} 次</span>}
        {s.board_count > 1 && <Badge tone="red">{s.board_count} 连板</Badge>}
        {s.is_st && <Badge tone="amber">ST</Badge>}
        {s.is_new && <Badge tone="purple">次新</Badge>}
        {s.status && s.status !== 'verified' && <VerifyBadge status={s.status} />}
      </div>
    </div>
  )
}

export default function LimitLadder() {
  const nav = useNavigate()
  const { data, loading, error, reload } = useApi('/limit-ladder')
  const [tab, setTab] = useState('ladder')
  const [view, setView] = useState('board')

  const d = data
  const st = d?.stats || {}
  const ladder = (d?.ladder || []).slice().reverse()
  const all = useMemo(() => (d?.ladder || []).flatMap((lv) => lv.stocks || []), [d])
  const tabs = [
    { key: 'ladder', label: '连板梯队', count: all.length },
    { key: 'broken', label: '炸板', count: (d?.broken || []).length },
    { key: 'limit_down', label: '跌停', count: (d?.limit_down || []).length },
    { key: 'yesterday', label: '昨日涨停对照', count: (d?.yesterday_perf || []).length },
  ]

  if (loading && !d) return <Loading height={300} text="加载连板梯队…" />
  if (error && !d) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>

  const renderStockTable = (rows, extraCol) => (
    <div className="tbl-wrap">
      <table className="tbl">
        <thead><tr><th>#</th><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th className="r">连板</th><th>板块</th><th>首封 / 末封</th><th className="r">开板</th><th className="r">封单额</th><th className="r">换手</th><th className="r">成交额</th><th>核验</th></tr></thead>
        <tbody>
          {rows.map((s, i) => (
            <tr key={s.code} className="clickable" onClick={() => nav('/stocks/' + s.code)}>
              <td className="dim num">{i + 1}</td>
              <td><div className="name-cell"><span className="bold">{s.name} {s.is_st && <Badge tone="amber">ST</Badge>} {s.is_new && <Badge tone="purple">次新</Badge>}</span><small>{s.code}</small></div></td>
              <td className="r num">{fmt.num(s.price)}</td>
              <td className="r"><Pct value={s.pct_chg} bold /></td>
              <td className="r num">{s.board_count || '—'}{extraCol === 'promoted' && (s.promoted ? <Badge tone="red" className="mt8">晋级</Badge> : null)}</td>
              <td className="small">{s.sector_name || '—'}</td>
              <td className="small mono">{s.first_limit_time || '—'}{s.last_limit_time ? ` / ${s.last_limit_time}` : ''}</td>
              <td className="r num">{s.open_times ?? '—'}</td>
              <td className="r num">{s.seal_amount ? fmt.amount(s.seal_amount) : '—'}</td>
              <td className="r num">{fmt.num(s.turnover, 1)}%</td>
              <td className="r num">{fmt.amount(s.amount)}</td>
              <td><VerifyBadge status={s.status} /></td>
            </tr>
          ))}
          {rows.length === 0 && <tr><td colSpan={12} className="tbl-empty">暂无数据</td></tr>}
        </tbody>
      </table>
    </div>
  )

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="page-title">连板梯队 <span className="badge badge-blue">{d?.trade_date}</span><span className="badge badge-gold">最高 {st.max_board ?? 0} 板</span>{d?.mode === 'live' && <span className="badge badge-green">真实模式 · MCP limit_list_d</span>}</div>
          <div className="page-sub">{d?.data_note || '连板高度 = 连续涨停交易日数；未开板且封单充足的涨停股才进入梯队，炸板与跌停单独分组。'}</div>
        </div>
        <div className="page-actions"><button className="btn btn-sm" onClick={reload}><RefreshCw size={12} />刷新</button></div>
      </div>

      <div className="stat-row" style={{ gridTemplateColumns: 'repeat(7, minmax(0,1fr))' }}>
        <div className="stat"><div className="stat-label">涨停家数</div><div className="stat-value up">{st.limit_up ?? '—'}</div></div>
        <div className="stat"><div className="stat-label">跌停家数</div><div className="stat-value down">{st.limit_down ?? '—'}</div></div>
        <div className="stat"><div className="stat-label">炸板家数</div><div className="stat-value warnc">{st.broken ?? '—'}</div><div className="stat-sub">炸板率 {fmt.num(st.broken_rate, 1)}%</div></div>
        <div className="stat"><div className="stat-label">连板晋级率</div><div className="stat-value">{st.promotion_rate === null || st.promotion_rate === undefined ? '—' : `${fmt.num(st.promotion_rate, 1)}%`}</div><div className="stat-sub">晋级 {st.yesterday_promoted ?? 0} / {st.yesterday_total ?? 0}</div></div>
        <div className="stat"><div className="stat-label">昨日涨停今表现</div><div className={`stat-value ${fmt.pctClass(st.yesterday_avg_pct)}`}>{st.yesterday_avg_pct === null || st.yesterday_avg_pct === undefined ? '—' : fmt.pct(st.yesterday_avg_pct)}</div><div className="stat-sub">延续率 {fmt.num(st.continuation_ratio, 1)}%</div></div>
        <div className="stat"><div className="stat-label">涨停封单总额</div><div className="stat-value" style={{ fontSize: 17 }}>{fmt.amount(st.seal_total)}</div><div className="stat-sub">早盘封板 {st.early_seal_count ?? 0} 家</div></div>
        <div className="stat"><div className="stat-label">一字板</div><div className="stat-value">{st.one_word_count ?? 0}</div><div className="stat-sub">涨停成交额 {fmt.amount(st.limit_up_amount)}</div></div>
      </div>

      <Tabs tabs={tabs} value={tab} onChange={setTab}
        right={tab === 'ladder' && (
          <div className="tabs">
            <button className={`tab ${view === 'board' ? 'active' : ''}`} onClick={() => setView('board')}><LayoutGrid size={12} />梯队视图</button>
            <button className={`tab ${view === 'table' ? 'active' : ''}`} onClick={() => setView('table')}><List size={12} />表格视图</button>
          </div>
        )} />

      {tab === 'ladder' && (
        view === 'board' ? (
          <div className="grid" style={{ gridTemplateColumns: `repeat(${Math.max(1, ladder.length)}, minmax(190px, 1fr))`, gap: 10, overflowX: 'auto' }}>
            {ladder.map((lv) => (
              <div key={lv.height} className="panel" style={{ minWidth: 190 }}>
                <div className="panel-head" style={{ background: lv.height >= 4 ? 'rgba(245,69,92,0.1)' : undefined }}>
                  <div className="panel-title"><h3 className="gold">{lv.height} 连板</h3><span className="panel-sub">{lv.count} 家</span></div>
                </div>
                <div className="panel-body col" style={{ gap: 8, padding: 10 }}>
                  {(lv.stocks || []).map((s) => <StockCard key={s.code} s={s} nav={nav} />)}
                </div>
              </div>
            ))}
            {ladder.length === 0 && <Empty text="暂无涨停梯队数据（真实模式可先同步真实数据）" height={200} />}
          </div>
        ) : (
          <Panel pad={false} title={`连板个股（${all.length}）`}>{renderStockTable(all)}</Panel>
        )
      )}
      {tab === 'broken' && (
        <Panel pad={false} title={`炸板股（${(d?.broken || []).length}）`} subtitle="曾触及涨停但收盘未封住；炸板率高说明分歧加大">
          {(d?.broken || []).length === 0 ? <Empty text="当日无炸板股" /> : <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th>板块</th><th>首封时间</th><th className="r">开板次数</th><th className="r">封单/成交</th><th className="r">换手</th><th className="r">量比</th><th>核验</th></tr></thead>
            <tbody>
              {(d?.broken || []).map((s) => (
                <tr key={s.code} className="clickable" onClick={() => nav('/stocks/' + s.code)}>
                  <td><div className="name-cell"><span className="bold">{s.name}</span><small>{s.code}</small></div></td>
                  <td className="r num">{fmt.num(s.price)}</td><td className="r"><Pct value={s.pct_chg} /></td><td className="small">{s.sector_name}</td>
                  <td className="mono small">{s.first_limit_time || '—'}</td><td className="r num">{s.open_times ?? '—'}</td><td className="r num">{fmt.amount(s.seal_amount)}</td>
                  <td className="r num">{fmt.num(s.turnover, 1)}%</td><td className="r num">{fmt.num(s.volume_ratio, 2)}</td><td><VerifyBadge status={s.status} /></td>
                </tr>
              ))}
            </tbody>
          </table></div>}
        </Panel>
      )}
      {tab === 'limit_down' && (
        <Panel pad={false} title={`跌停股（${(d?.limit_down || []).length}）`} subtitle="亏钱效应与情绪冰点的重要观察指标">
          {(d?.limit_down || []).length === 0 ? <Empty text="当日无跌停股" /> : <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>名称</th><th className="r">现价</th><th className="r">涨跌幅</th><th>板块</th><th className="r">封单额</th><th className="r">换手</th><th className="r">成交额</th><th>核验</th></tr></thead>
            <tbody>
              {(d?.limit_down || []).map((s) => (
                <tr key={s.code} className="clickable" onClick={() => nav('/stocks/' + s.code)}>
                  <td><div className="name-cell"><span className="bold">{s.name}</span><small>{s.code}</small></div></td>
                  <td className="r num">{fmt.num(s.price)}</td><td className="r"><Pct value={s.pct_chg} /></td><td className="small">{s.sector_name}</td>
                  <td className="r num">{fmt.amount(s.seal_amount)}</td><td className="r num">{fmt.num(s.turnover, 1)}%</td><td className="r num">{fmt.amount(s.amount)}</td><td><VerifyBadge status={s.status} /></td>
                </tr>
              ))}
            </tbody>
          </table></div>}
        </Panel>
      )}
      {tab === 'yesterday' && (
        <Panel pad={false} title={`昨日涨停股今日表现（${(d?.yesterday_perf || []).length}）`} subtitle="用于观察溢价/折价与晋级率，判断接力环境">
          {(d?.yesterday_perf || []).length === 0 ? <Empty text="暂无昨日涨停对照（真实模式需历史同步）" /> : <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>名称</th><th className="r">昨日连板</th><th className="r">今日涨跌幅</th><th className="r">现价</th><th>今日状态</th><th>是否晋级</th><th>板块</th><th>核验</th></tr></thead>
            <tbody>
              {(d?.yesterday_perf || []).map((s) => (
                <tr key={s.code} className="clickable" onClick={() => nav('/stocks/' + s.code)}>
                  <td><div className="name-cell"><span className="bold">{s.name}</span><small>{s.code}</small></div></td>
                  <td className="r num">{s.prev_board_count} 板</td><td className="r"><Pct value={s.current_pct_chg} bold /></td><td className="r num">{fmt.num(s.current_price)}</td>
                  <td>{s.current_limit_state === 'sealed' ? <Badge tone="red">涨停</Badge> : s.current_limit_state === 'broken' ? <Badge tone="amber">炸板</Badge> : s.current_limit_state === 'limit_down' ? <Badge tone="green">跌停</Badge> : <Badge tone="muted">正常</Badge>}</td>
                  <td>{s.promoted ? <Badge tone="red">晋级成功</Badge> : <span className="muted">未晋级</span>}</td>
                  <td className="small">{s.sector_name}</td><td><VerifyBadge status={s.status} /></td>
                </tr>
              ))}
            </tbody>
          </table></div>}
        </Panel>
      )}

      <div className="grid g2">
        <Panel title="规则说明">
          <div className="col" style={{ gap: 6 }}>
            {d?.notes && Object.entries(d.notes).map(([k, v]) => (
              <div key={k} className="kv"><span className="kv-k">{ { rules: '连板口径', ladder: '入梯规则', yesterday: '昨日对照', new_st: 'ST/次新', actual_scope: '覆盖范围' }[k] || k }</span><span className="kv-v small">{v}</span></div>
            ))}
          </div>
        </Panel>
        <Panel title="口径提示">
          <div className="note" style={{ lineHeight: 1.75 }}>
            {d?.mode === 'demo' ? '演示模式中 D1（2026-12-22，扩散日）与 D2（2026-12-18，退潮日）为两个独立情景交易日，不存在连续交易日关系：D2 的「昨日涨停对照」指向 D2 前一交易日的情景设定，而非 D1。' : '真实模式连板高度、涨停/炸板/跌停池来自 Tushare MCP limit_list_d 全市场统计；昨日涨停对照需要额外历史同步，当前以占位符展示。'}
            <div className="mt8">梯队高度、炸板率与晋级率共同决定市场情绪阶段；情绪进入「退潮」或「冰点」时，策略会将核心层上限降为 0，只保留观察与风险提示。</div>
          </div>
        </Panel>
      </div>
    </div>
  )
}
