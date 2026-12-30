import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import { ToastProvider } from '../components/Toast'
import { AskAtlasProvider } from '../features/ai/AskAtlasContext'

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      }),
  )
  return (
    <QueryClientProvider client={client}>
      <ToastProvider>
        <AskAtlasProvider>{children}</AskAtlasProvider>
      </ToastProvider>
    </QueryClientProvider>
  )
}
