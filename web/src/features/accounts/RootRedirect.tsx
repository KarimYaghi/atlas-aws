import { Compass } from 'lucide-react'
import { useState } from 'react'
import { Navigate } from 'react-router'

import { ApiError } from '../../api/client'
import { useAccounts } from '../../api/queries'
import { Button } from '../../components/Button'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { RegisterAccountDialog } from './RegisterAccountDialog'

/** `/` — forward to the first account's inventory, or invite registration. */
export function RootRedirect() {
  const { data: accounts, isPending, error, refetch } = useAccounts()
  const [registerOpen, setRegisterOpen] = useState(false)

  if (isPending) {
    return (
      <div className="mx-auto mt-24 flex w-80 flex-col gap-3">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-4 w-64" />
        <Skeleton className="h-4 w-56" />
      </div>
    )
  }

  if (error) {
    return (
      <div className="mx-auto mt-24 max-w-lg">
        <ErrorPanel
          message={error instanceof ApiError ? error.message : 'Failed to load accounts.'}
          onRetry={() => void refetch()}
        />
      </div>
    )
  }

  const first = accounts[0]
  if (first) {
    return <Navigate to={`/a/${encodeURIComponent(first.account.alias)}/inventory`} replace />
  }

  return (
    <>
      <EmptyState
        icon={Compass}
        title="No accounts registered"
        message="Register a client account to start mapping its infrastructure."
        action={
          <Button variant="primary" onClick={() => setRegisterOpen(true)}>
            Register account…
          </Button>
        }
      />
      <RegisterAccountDialog open={registerOpen} onClose={() => setRegisterOpen(false)} />
    </>
  )
}
