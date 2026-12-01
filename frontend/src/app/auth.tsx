import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { AUTH_EXPIRED_EVENT, getCurrentUser, getToken, setToken } from '../api/client'
import type { Role, TokenOut, User } from '../api/types'
import { useLanguage } from './i18n'

type AuthState =
  | { status: 'loading'; user: null }
  | { status: 'signed-out'; user: null }
  | { status: 'signed-in'; user: User }

type Ctx = AuthState & {
  signIn: (token: TokenOut) => void
  signOut: () => void
  refresh: () => Promise<void>
  can: (...roles: Role[]) => boolean
}

const AuthContext = createContext<Ctx | null>(null)

/** Who is signed in: the JWT in localStorage.token, checked against GET /me on start. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>(() => (getToken() ? { status: 'loading', user: null } : { status: 'signed-out', user: null }))
  const { setLang } = useLanguage()

  const refresh = useCallback(async () => {
    if (!getToken()) {
      setState({ status: 'signed-out', user: null })
      return
    }
    try {
      const user = await getCurrentUser()
      setState({ status: 'signed-in', user })
    } catch {
      setToken(null)
      setState({ status: 'signed-out', user: null })
    }
  }, [])

  useEffect(() => {
    void refresh()
    const expired = () => setState({ status: 'signed-out', user: null })
    window.addEventListener(AUTH_EXPIRED_EVENT, expired)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, expired)
  }, [refresh])

  const signIn = useCallback(
    (token: TokenOut) => {
      setToken(token.access_token)
      setLang(token.user.language)
      setState({ status: 'signed-in', user: token.user })
    },
    [setLang],
  )

  const signOut = useCallback(() => {
    setToken(null)
    setState({ status: 'signed-out', user: null })
  }, [])

  const can = useCallback((...roles: Role[]) => state.status === 'signed-in' && roles.includes(state.user.role), [state])

  const value = useMemo(() => ({ ...state, signIn, signOut, refresh, can }), [state, signIn, signOut, refresh, can])
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): Ctx {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth outside AuthProvider')
  return ctx
}

/** The signed-in user (pages behind RequireAuth only). */
export function useUser(): User {
  const auth = useAuth()
  if (auth.status !== 'signed-in') throw new Error('useUser on a public page')
  return auth.user
}
