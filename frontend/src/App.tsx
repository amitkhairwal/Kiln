import { useQuery } from '@tanstack/react-query'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { api } from './api'
import { useAuth } from './auth'
import InstanceDetail from './pages/InstanceDetail'
import Instances from './pages/Instances'
import Keys from './pages/Keys'
import Login from './pages/Login'
import Usage from './pages/Usage'

function Shell({ children }: { children: React.ReactNode }) {
  const { logout } = useAuth()
  const me = useQuery({ queryKey: ['me'], queryFn: api.me, staleTime: Infinity })

  return (
    <>
      <header className="top">
        <span className="wordmark">kiln</span>
        <nav>
          <NavLink to="/" end>Instances</NavLink>
          <NavLink to="/usage">Usage</NavLink>
          <NavLink to="/keys">API keys</NavLink>
        </nav>
        <span className="spacer" />
        <span className="muted">{me.data?.email}</span>
        <button className="link" onClick={logout}>Sign out</button>
      </header>
      <main>{children}</main>
    </>
  )
}

export default function App() {
  const { signedIn } = useAuth()
  if (!signedIn) return <Login />

  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Instances />} />
        <Route path="/instances/:id" element={<InstanceDetail />} />
        <Route path="/usage" element={<Usage />} />
        <Route path="/keys" element={<Keys />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Shell>
  )
}
