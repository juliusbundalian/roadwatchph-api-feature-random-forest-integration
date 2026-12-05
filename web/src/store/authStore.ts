import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface AuthState {
  deviceId: string | null
  apiKey: string | null
  setCredentials: (deviceId: string, apiKey: string) => void
  clearCredentials: () => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      deviceId: null,
      apiKey: null,
      setCredentials: (deviceId, apiKey) => set({ deviceId, apiKey }),
      clearCredentials: () => set({ deviceId: null, apiKey: null }),
    }),
    { name: 'roadwatch-auth' },
  ),
)
