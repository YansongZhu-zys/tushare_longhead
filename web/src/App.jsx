import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { Link, NavLink, Navigate, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity, Bell, ChevronDown, Clock, Flame, GitBranch, Landmark, Layers, LayoutDashboard, LineChart, LogOut, Menu, Newspaper,
  RefreshCw, Search, Settings, Sparkles, User as UserIcon, Wifi, WifiOff, X, Zap, ShieldAlert, AlertTriangle,
} from 'lucide-react'
import { api, fmt, useApi } from './lib/api'
import { rt, useRealtime } from './lib/rt'
import { Modal, Spinner, ToastHost, toast, Toggle } from './lib/ui'
import Login from './pages/Login'
import Overview from './pages/Overview'
import IndexDetail from './pages/IndexDetail'
import SectorDetail from './pages/SectorDetail'
import StockDetail from './pages/StockDetail'
import DragonTiger from './pages/DragonTiger'
import LimitLadder from './pages/LimitLadder'
import IntradayLinkage from './pages/IntradayLinkage'
import Anomalies from './pages/Anomalies'
import NewsChains from './pages/NewsChains'
import HotStocks from './pages/HotStocks'
import Backtest from './pages/Backtest'
import Evolution from './pages/Evolution'
import Jobs from './pages/Jobs'
import AIConfig from './pages/AIConfig'
import SettingsPage from './pages/Settings'

export const AppCtx = createContext(null)
export const useApp = () => useContext(AppCtx)

const NAV = [
  { group: '市场', items: [
    { to: '/overview', label: '行情总览', icon: LayoutDashboard },
    { to: '/dragon-tiger', label: '龙虎榜', icon: Landmark },
    { to: '/limit-ladder', label: '连板梯队', icon: Layers },
    { to: '/intraday-linkage', label: '分时联动', icon: Activity },
    { to: '/alerts', label: '异动触发', icon: Zap },
    { to: '/news-chains', label: '资讯与因果链', icon: Newspaper },
  ] },
  { group: '洞察', items: [{ to: '/strategies/hot-stocks', label: '热门个股策略', icon: Flame }] },
  { group: '研究', items: [
    { to: '/research/backtest', label: '回溯与回测', icon: LineChart },
    { to: '/research/evolution', label: '策略进化', icon: GitBranch },
  ] },
  { group: '运营', items: [
    { to: '/ops/jobs', label: '定时任务', icon: Clock },
    { to: '/ops/ai', label: 'AI 接口配置', icon: Sparkles, admin: true },
    { to: '/ops/settings', label: '系统设置', icon: Settings, admin: true },
  ] },
]

const CRUMBS = [
  ['/overview', '行情总览'], ['/dragon-tiger', '龙虎榜'], ['/limit-ladder', '连板梯队'], ['/intraday-linkage', '分时联动'],
  ['/alerts', '异动触发'], ['/news-chains', '财经资讯与因果链'], ['/strategies/hot-stocks', '热门个股策略'],
  ['/research/backtest', '回溯与回测'], ['/research/evolution', '策略进化'], ['/ops/jobs', '定时任务'],
  ['/ops/ai', 'AI 接口配置'], ['/ops/settings', '系统设置'], ['/indices/', '指数详情'], ['/boards/', '板块详情'], ['/stocks/', '个股详情'],
]

export function NoAccess({ text }) {
  return (
    <div className="page"><div className="panel" style={{ maxWidth: 560, margin: '40px auto' }}>
      <div className="panel-body" style={{ textAlign: 'center', padding: 32 }}>
        <ShieldAlert size={32} color="#f2a33a" />
        <h3 style={{ margin: '12px 0 6px' }}>无权限访问</h3>
        <p className="muted">{text || '当前账号角色无权访问该页面，请切换到管理员账号。'}</p>
        <Link to="/overview" className="btn mt8">返回行情总览</Link>
      </div>
    </div></div>
  )
}

function TopBar({ meta, refreshMeta, realtime, setMobileOpen }) {
  const [q, setQ] = useState('')
  const [results, setResults] = useState([])
  const [showSearch, setShowSearch] = useState(false)
  const [userPop, setUserPop] = useState(false)
  const [switchOpen, setSwitchOpen] = useState(false)
  const [switching, setSwitching] = useState(false)
  const [switchErr, setSwitchErr] = useState('')
  const nav = useNavigate()
  const loc = useLocation()
  const popRef = useRef(null)

  useEffect(() => {
    const onDoc = (e) => { if (popRef.current && !popRef.current.contains(e.target)) setUserPop(false) }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [])
  useEffect(() => {
    if (!q.trim()) { setResults([]); return }
    const t = setTimeout(async () => {
      try { const d = await api('/search?q=' + encodeURIComponent(q.trim())); setResults(d.items || []); setShowSearch(true) } catch (e) { setResults([]) }
    }, 180)
    return () => clearTimeout(t)
  }, [q])

  const crumb = (CRUMBS.find(([p]) => loc.pathname.startsWith(p)) || [, '行情总览'])[1]
  const user = meta?.user || {}
  const mode = meta?.data_mode || 'demo'
  const isAdmin = user.role === 'admin'

  const doSwitch = async () => {
    const target = mode === 'demo' ? 'live' : 'demo'
    setSwitching(true); setSwitchErr('')
    try {
      const res = await api('/system/data-mode', { method: 'POST', body: { mode: target } })
      if (res.ok) {
        toast(target === 'live' ? '已切换到真实模式（MCP + 腾讯公开行情）' : '已切换到演示模式', 'ok')
        setSwitchOpen(false)
        await refreshMeta(true)
        nav('/overview')
      } else {
        setSwitchErr(res.message || '切换失败，已保持当前数据模式')
      }
    } catch (e) {
      setSwitchErr(e.message)
    } finally { setSwitching(false) }
  }
  const doLogout = async () => {
    try { await api('/auth/logout', { method: 'POST' }) } catch (e) { /* ignore */ }
    window.location.href = '/login'
  }
  const sseCls = realtime.status === 'live' ? 'live' : realtime.status === 'reconnecting' ? 'err' : 'off'

  return (
    <>
      <header className="topbar">
        <button className="icon-btn" onClick={() => setMobileOpen && setMobileOpen(true)} style={{ display: 'none' }}><Menu size={16} /></button>
        <div className="crumb">{crumb}</div>
        <span className="top-chip"><Clock size={11} />{meta?.trade_date || '—'} · {meta?.session || '—'}</span>
        <span className={`top-chip ${mode === 'demo' ? 'demo' : 'live'}`}><span className="dot" />{mode === 'demo' ? '演示模式' : '真实模式'}</span>
        <button className="btn btn-sm" onClick={() => { setSwitchErr(''); setSwitchOpen(true) }} title="在演示数据与真实数据（Tushare MCP + 腾讯公开行情）之间切换">
          <RefreshCw size={12} />{mode === 'demo' ? '切换真实数据' : '切回演示模式'}
        </button>
        <div className="grow" />
        <div className="search-box">
          <Search size={14} />
          <input value={q} placeholder="搜索代码 / 名称（如 688101、半导体）" onChange={(e) => setQ(e.target.value)} onFocus={() => q && setShowSearch(true)} onBlur={() => setTimeout(() => setShowSearch(false), 180)} />
          {showSearch && results.length > 0 && (
            <div className="search-drop">
              {results.map((r) => (
                <div key={r.type + r.code} className="search-item" onMouseDown={() => { nav(r.link); setQ(''); setShowSearch(false) }}>
                  <span className="badge badge-muted">{{ index: '指数', sector: '板块', stock: '个股' }[r.type] || r.type}</span>
                  <span className="grow"><b>{r.name}</b> <span className="dim small">{r.code}</span></span>
                  <span className={fmt.pctClass(r.pct_chg)}>{fmt.pct(r.pct_chg)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <span className={`top-chip ${sseCls}`} title={realtime.lastEventAt ? '最近事件：' + fmt.time(realtime.lastEventAt) : '等待实时事件'}>
          {realtime.status === 'live' ? <Wifi size={11} /> : <WifiOff size={11} />}<span className="dot" />
          {realtime.status === 'live' ? '实时已连接' : realtime.status === 'reconnecting' ? '实时重连中' : '实时未连接'}
        </span>
        <button className="icon-btn" title="异动与告警" onClick={() => nav('/alerts')}>
          <Bell size={16} />{(meta?.active_alerts || 0) > 0 && <span className="count">{meta.active_alerts}</span>}
        </button>
        <div className="user-menu" ref={popRef}>
          <button className="user-btn" onClick={() => setUserPop((v) => !v)}>
            <UserIcon size={13} /><span>{user.display_name || user.username || '—'}</span>
            <span className="badge badge-gold">{ { admin: '管理员', analyst: '研究员', viewer: '观察者' }[user.role] || user.role }</span>
            <ChevronDown size={12} />
          </button>
          {userPop && (
            <div className="user-pop">
              <div className="u-name">{user.display_name || user.username}</div>
              <div className="u-role">账号 {user.username} · 角色 { { admin: '管理员', analyst: '研究员', viewer: '观察者' }[user.role] || user.role }</div>
              <Link to="/login" className="menu-item" onClick={() => setUserPop(false)}><UserIcon size={13} />切换演示账号</Link>
              <button className="menu-item" onClick={doLogout}><LogOut size={13} />退出登录</button>
            </div>
          )}
        </div>
      </header>
      <Modal open={switchOpen} onClose={() => !switching && setSwitchOpen(false)} title={mode === 'demo' ? '切换到真实数据模式' : '切回演示数据模式'}
        footer={<>
          <button className="btn" disabled={switching} onClick={() => setSwitchOpen(false)}>取消</button>
          <button className="btn btn-primary" disabled={switching} onClick={doSwitch}>{switching ? <><Spinner />{mode === 'demo' ? '正在通过 MCP + 腾讯同步真实行情…' : '切换中…'}</> : (mode === 'demo' ? '确认切换并同步' : '确认切回演示模式')}</button>
        </>}>
        {mode === 'demo' ? (
          <div className="col">
            <div className="callout info">将调用 <b>Tushare 官方 MCP</b>（首选通道）拉取当日指数、行业/概念板块、涨停/炸板/跌停池、龙虎榜与自选股日线，并用 <b>腾讯公开行情</b> 做实时价格交叉验证，写入隔离的 live 数据集，不会改动演示数据。</div>
            <ul className="list-plain muted small">
              <li>• 真实模式下不输出正式策略信号、回测与进化实验（覆盖不足，避免误导）。</li>
              <li>• 涨停/指数/自选股为 MCP + 腾讯双源核验；板块与龙虎榜当前仅 MCP 单源，界面会明确标注「单源」。</li>
              <li>• 若 MCP 或网络不可用，切换会失败并保持演示模式，不影响系统使用。</li>
              <li>• 令牌仅从本地 .env 读取，不经过浏览器。</li>
            </ul>
            {switchErr && <div className="callout danger">{switchErr}</div>}
          </div>
        ) : (
          <div className="col">
            <div className="callout">切回后将展示内置可复现演示数据（完整策略评分、回测、进化示例）。真实模式下同步的数据仍保留在 live 数据集，可随时再次切回。</div>
            {switchErr && <div className="callout danger">{switchErr}</div>}
          </div>
        )}
      </Modal>
    </>
  )
}

export function Layout() {
  const { meta, refreshMeta, realtime, setMeta } = useApp()
  const loc = useLocation()
  const nav = useNavigate()
  const [mobileOpen, setMobileOpen] = useState(false)
  const user = meta?.user || {}
  const isAdmin = user.role === 'admin'

  const markAlert = useCallback((env) => {
    if (env.type === 'anomaly.created' || env.type === 'alert.created') setMeta((m) => m ? { ...m, active_alerts: (m.active_alerts || 0) + 1 } : m)
  }, [setMeta])
  useRealtime(markAlert)

  return (
    <div className="app-shell">
      <aside className="sidebar" style={mobileOpen ? { position: 'fixed', zIndex: 90, height: '100vh' } : undefined}>
        <div className="brand">
          <div className="brand-logo">乘</div>
          <div className="brand-text"><div className="brand-name">乘极 · 研判 Agent</div><div className="brand-sub">A-SHARE INTELLIGENCE</div></div>
        </div>
        <nav className="side-nav">
          {NAV.map((g) => (
            <div className="nav-group" key={g.group}>
              <div className="nav-group-title">{g.group}</div>
              {g.items.map((it) => {
                const Icon = it.icon
                return (
                  <NavLink key={it.to} to={it.to} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`} onClick={() => setMobileOpen(false)}>
                    <Icon size={15} /><span>{it.label}</span>{it.admin && !isAdmin && <span className="badge badge-muted">管理员</span>}
                  </NavLink>
                )
              })}
            </div>
          ))}
        </nav>
        <div className="nav-foot">
          <div>数据模式：{meta?.data_mode === 'live' ? '真实（MCP+腾讯）' : '演示（内置种子）'}</div>
          <div style={{ marginTop: 3 }}>MCP：{meta?.mcp?.connected ? `已连接 · ${meta.mcp.tool_count} 工具` : '不可用（自动降级）'}</div>
        </div>
      </aside>
      <div className="main-area">
        <TopBar meta={meta} refreshMeta={refreshMeta} realtime={realtime} />
        {meta?.data_mode === 'demo' && (
          <div className="banner">
            <AlertTriangle size={13} />演示数据模式：零凭证、离线可启动；行情、个股、资讯与因果链均为内置可复现合成数据，仅用于功能演示与复盘，不构成投资建议。
          </div>
        )}
        {meta?.data_mode === 'live' && (
          <div className="banner" style={{ background: 'rgba(43,182,115,0.09)', color: '#8fd9b3' }}>
            <Wifi size={13} />真实数据模式：指数/自选股/涨停池来自 Tushare MCP + 腾讯公开行情交叉验证；板块、龙虎榜当前为 MCP 单源（已标注）；策略信号与回测在真实模式暂不输出。
          </div>
        )}
        {meta?.scenario && meta.scenario.code && meta.scenario.code !== 'D0' && (
          <div className="banner scenario"><ShieldAlert size={13} />演练场景 {meta.scenario.code} · {meta.scenario.label}：{meta.scenario.banner || '当前为演练降级/故障场景，可在系统设置中恢复 D0'}</div>
        )}
        <div className="page" key={(meta?.data_mode || 'demo') + ':' + (meta?.trade_date || '') + ':' + (meta?.scenario?.code || 'D0')}>
          <Outlet />
        </div>
      </div>
      <ToastHost />
    </div>
  )
}

function RealtimeConnector({ setRealtime, setMeta }) {
  useEffect(() => {
    let es = null
    let closed = false
    let retry = null
    const connect = () => {
      if (closed) return
      try {
        es = new EventSource('/api/v1/stream?channels=market,ops')
        es.onopen = () => setRealtime((r) => ({ ...r, status: 'live' }))
        es.onmessage = (ev) => {
          let env = null
          try { env = JSON.parse(ev.data) } catch (e) { return }
          if (env.type === 'stream.ready') { setRealtime((r) => ({ ...r, status: 'live' })); return }
          setRealtime((r) => ({ ...r, status: 'live', lastEventAt: env.occurred_at || new Date().toISOString(), tick: env.type === 'market.tick' ? (r.tick || 0) + 1 : r.tick, lastEvent: env }))
          if (env.type === 'mode.changed' || env.type === 'scenario.changed') setMeta((m) => m)
          rt.emit(env)
        }
        es.onerror = () => {
          setRealtime((r) => ({ ...r, status: 'reconnecting' }))
          try { es.close() } catch (e) { /* ignore */ }
          if (!closed) { clearTimeout(retry); retry = setTimeout(connect, 3500) }
        }
      } catch (e) {
        setRealtime((r) => ({ ...r, status: 'off' }))
      }
    }
    connect()
    return () => { closed = true; clearTimeout(retry); if (es) es.close() }
  }, [setRealtime, setMeta])
  return null
}

export default function App() {
  const [meta, setMeta] = useState(null)
  const [metaErr, setMetaErr] = useState('')
  const [realtime, setRealtime] = useState({ status: 'connecting', lastEventAt: '', tick: 0, lastEvent: null })
  const loc = useLocation()

  const refreshMeta = useCallback(async (silent = false) => {
    try {
      const m = await api('/meta')
      setMeta(m); setMetaErr('')
      return m
    } catch (e) {
      if (e.status === 401) { setMeta(null) } else setMetaErr(e.message)
      return null
    }
  }, [])

  useEffect(() => { refreshMeta() }, [refreshMeta, loc.pathname === '/login'])
  useEffect(() => {
    if (!meta) return
    const t = setInterval(() => refreshMeta(true), 20000)
    return () => clearInterval(t)
  }, [meta && meta.user && meta.user.username, refreshMeta])

  const ctx = useMemo(() => ({ meta, setMeta, refreshMeta, realtime }), [meta, refreshMeta, realtime])
  const authed = !!meta

  if (!authed && loc.pathname !== '/login') {
    if (metaErr) return <div className="login-page"><div className="login-card"><h1>无法连接后端</h1><div className="sub">{metaErr}</div><button className="btn btn-primary" onClick={() => refreshMeta()}>重试</button></div></div>
    return <div className="login-page"><div className="loading"><Spinner size={18} />正在加载系统…</div></div>
  }
  return (
    <AppCtx.Provider value={ctx}>
      {meta && <RealtimeConnector setRealtime={setRealtime} setMeta={setMeta} />}
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route element={authed ? <Layout /> : <Navigate to="/login" replace />}>
          <Route path="/" element={<Navigate to="/overview" replace />} />
          <Route path="/overview" element={<Overview />} />
          <Route path="/indices/:code" element={<IndexDetail />} />
          <Route path="/boards/:code" element={<SectorDetail />} />
          <Route path="/stocks/:code" element={<StockDetail />} />
          <Route path="/dragon-tiger" element={<DragonTiger />} />
          <Route path="/limit-ladder" element={<LimitLadder />} />
          <Route path="/intraday-linkage" element={<IntradayLinkage />} />
          <Route path="/alerts" element={<Anomalies />} />
          <Route path="/news-chains" element={<NewsChains />} />
          <Route path="/strategies/hot-stocks" element={<HotStocks />} />
          <Route path="/research/backtest" element={<Backtest />} />
          <Route path="/research/evolution" element={<Evolution />} />
          <Route path="/ops/jobs" element={<Jobs />} />
          <Route path="/ops/ai" element={meta?.user?.role === 'admin' ? <AIConfig /> : <NoAccess />} />
          <Route path="/ops/settings" element={meta?.user?.role === 'admin' ? <SettingsPage /> : <NoAccess />} />
          <Route path="*" element={<div className="page"><div className="panel"><div className="panel-body"><h3>页面不存在</h3><Link className="btn mt8" to="/overview">返回行情总览</Link></div></div></div>} />
        </Route>
      </Routes>
    </AppCtx.Provider>
  )
}
