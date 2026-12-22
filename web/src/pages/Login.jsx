import React, { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, KeyRound, ShieldCheck, Sparkles } from 'lucide-react'
import { api } from '../lib/api'
import { useApp } from '../App'
import { Spinner, toast } from '../lib/ui'

const DEMO = [
  { u: 'admin', p: 'admin123', label: '管理员', desc: '全权限 · admin' },
  { u: 'analyst', p: 'analyst123', label: '研究员', desc: '策略/实验 · analyst' },
  { u: 'viewer', p: 'viewer123', label: '观察者', desc: '只读 · viewer' },
]

export default function Login() {
  const { meta, refreshMeta } = useApp()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('admin123')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const nav = useNavigate()
  const [sp] = useSearchParams()

  const doLogin = async (u = username, p = password) => {
    setBusy(true); setError('')
    try {
      await api('/auth/login', { method: 'POST', body: { username: u, password: p } })
      const m = await refreshMeta()
      toast(`已登录：${m?.user?.display_name || u}（${ { admin: '管理员', analyst: '研究员', viewer: '观察者' }[m?.user?.role] || '' }）`, 'ok')
      nav(sp.get('redirect') || '/overview', { replace: true })
    } catch (e) {
      setError(e.message)
    } finally { setBusy(false) }
  }

  if (meta && meta.user) {
    return (
      <div className="login-page">
        <div className="login-card">
          <div className="brand-logo" style={{ width: 40, height: 40, fontSize: 20 }}>乘</div>
          <h1>已登录</h1>
          <div className="sub">当前账号：<b>{meta.user.display_name}</b>（{meta.user.username} · { { admin: '管理员', analyst: '研究员', viewer: '观察者' }[meta.user.role] }）。可切换其他演示账号，或直接进入系统。</div>
          <Link to="/overview" className="btn btn-primary" style={{ width: '100%', padding: '9px 12px' }}><ArrowRight size={15} />进入行情总览</Link>
          <div className="demo-accounts" style={{ marginTop: 14 }}>
            {DEMO.map((d) => (
              <button key={d.u} className="demo-acc" disabled={busy} onClick={() => { setUsername(d.u); setPassword(d.p); doLogin(d.u, d.p) }}>
                <b>{d.label}</b><small>{d.u}</small>
              </button>
            ))}
          </div>
          {error && <div className="callout danger mt8">{error}</div>}
        </div>
      </div>
    )
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="brand-logo" style={{ width: 40, height: 40, fontSize: 20 }}>乘</div>
        <h1>乘极 · A 股实时研判 Agent</h1>
        <div className="sub">指数 / 板块 / 个股实时研判 · 龙虎榜 · 连板梯队 · 资讯因果链 · 六维评分与策略进化。系统仅用于投研复盘，不构成投资建议。</div>
        <form className="col" onSubmit={(e) => { e.preventDefault(); doLogin() }}>
          <label className="field"><span className="field-label">账号</span>
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" placeholder="用户名" />
          </label>
          <label className="field"><span className="field-label">密码</span>
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" placeholder="密码" />
          </label>
          {error && <div className="callout danger">{error}</div>}
          <button type="submit" className="btn btn-primary" disabled={busy} style={{ padding: '9px 12px', fontSize: 13 }}>
            {busy ? <><Spinner />登录中…</> : <><KeyRound size={14} />登录</>}
          </button>
        </form>
        <div className="demo-accounts">
          {DEMO.map((d) => (
            <button key={d.u} className="demo-acc" disabled={busy} onClick={() => { setUsername(d.u); setPassword(d.p); doLogin(d.u, d.p) }}>
              <b>{d.label}</b><small>{d.desc}</small>
            </button>
          ))}
        </div>
        <div className="note mt8" style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
          <ShieldCheck size={13} style={{ marginTop: 2, flexShrink: 0 }} />
          演示环境默认自动以管理员身份访问，但所有写操作均按 RBAC 校验权限；上表为三个演示账号及密码，可用于验证只读/研究员/管理员权限差异。
        </div>
        <div className="note mt8" style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
          <Sparkles size={13} style={{ marginTop: 2, flexShrink: 0 }} />
          演示模式零凭证、离线可运行；真实模式通过 Tushare 官方 MCP + 腾讯公开行情交叉验证，可在顶栏一键切换。
        </div>
      </div>
    </div>
  )
}
