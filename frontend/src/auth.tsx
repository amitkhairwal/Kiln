import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, setToken, setUnauthorizedHandler } from './api'

const STORAGE_KEY = 'kiln.token'

// Storage can throw (private windows, blocked cookies), and the app works without it.
function readStored(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

function writeStored(value: string | null) {
  try {
    if (value) localStorage.setItem(STORAGE_KEY, value)
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    // Not remembering the login is better than failing to log in.
  }
}

interface Auth {
  signedIn: boolean
  login: (email: string, password: string) => Promise<void>
  signup: (email: string, password: string) => Promise<void>
  logout: () => void
}

const AuthContext = createContext<Auth | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [token, setTokenState] = useState(() => {
    const stored = readStored()
    setToken(stored) // before the first request is made
    return stored
  })

  const logout = useCallback(() => {
    setToken(null)
    writeStored(null)
    setTokenState(null)
    queryClient.clear() // nothing from this user should be left for the next one
  }, [queryClient])

  useEffect(() => setUnauthorizedHandler(logout), [logout])

  const login = useCallback(async (email: string, password: string) => {
    const { access_token } = await api.login(email, password)
    setToken(access_token)
    writeStored(access_token)
    setTokenState(access_token)
  }, [])

  const signup = useCallback(
    async (email: string, password: string) => {
      await api.signup(email, password)
      await login(email, password)
    },
    [login],
  )

  const value = useMemo(
    () => ({ signedIn: token !== null, login, signup, logout }),
    [token, login, signup, logout],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): Auth {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
