import { useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate } from 'react-router'

import { ApiError } from '../../api/client'
import { useCreateAccount } from '../../api/queries'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { useToast } from '../../components/Toast'

function Field({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: ReactNode
}) {
  return (
    <label className="block">
      <span className="mb-1 flex items-baseline justify-between text-sm text-lo">
        {label}
        {hint && <span className="text-2xs">{hint}</span>}
      </span>
      {children}
    </label>
  )
}

const INPUT =
  'h-9 w-full rounded-md border border-line bg-ink-2 px-3 text-sm text-hi placeholder:text-lo'

interface RegisterAccountDialogProps {
  open: boolean
  onClose: () => void
}

export function RegisterAccountDialog({ open, onClose }: RegisterAccountDialogProps) {
  const [alias, setAlias] = useState('')
  const [accountId, setAccountId] = useState('')
  const [roleArn, setRoleArn] = useState('')
  const [regions, setRegions] = useState('')
  const [clientName, setClientName] = useState('')
  const [profile, setProfile] = useState('')
  const [validationError, setValidationError] = useState<string | null>(null)

  const create = useCreateAccount()
  const navigate = useNavigate()
  const toast = useToast()

  function reset() {
    setAlias('')
    setAccountId('')
    setRoleArn('')
    setRegions('')
    setClientName('')
    setProfile('')
    setValidationError(null)
    create.reset()
  }

  function close() {
    reset()
    onClose()
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    setValidationError(null)
    if (!alias.trim() || alias.trim().length > 64) {
      setValidationError('Alias is required (max 64 characters).')
      return
    }
    if (!/^\d{12}$/.test(accountId.trim())) {
      setValidationError('Account ID must be exactly 12 digits.')
      return
    }
    if (!roleArn.trim()) {
      setValidationError('Role ARN is required.')
      return
    }
    const payload = {
      alias: alias.trim(),
      account_id: accountId.trim(),
      role_arn: roleArn.trim(),
      regions: regions
        .split(',')
        .map((r) => r.trim())
        .filter(Boolean),
      client_name: clientName.trim() || null,
      profile: profile.trim() || null,
    }
    create.mutate(payload, {
      onSuccess: (account) => {
        toast.push('ok', `Account ${account.alias} registered`)
        close()
        navigate(`/a/${encodeURIComponent(account.alias)}/inventory`)
      },
    })
  }

  const apiError =
    create.error instanceof ApiError
      ? create.error.message
      : create.error
        ? 'Registration failed — is the API reachable?'
        : null
  const error = validationError ?? apiError

  return (
    <Dialog open={open} onClose={close} title="Register account">
      <form onSubmit={onSubmit} className="flex flex-col gap-3.5">
        <Field label="Alias" hint="short handle used in URLs">
          <input
            className={INPUT}
            value={alias}
            onChange={(e) => setAlias(e.target.value)}
            placeholder="acme-prod"
            autoFocus
          />
        </Field>
        <Field label="Account ID" hint="12 digits">
          <input
            className={`${INPUT} font-mono`}
            value={accountId}
            onChange={(e) => setAccountId(e.target.value)}
            placeholder="123456789012"
            inputMode="numeric"
          />
        </Field>
        <Field label="Role ARN">
          <input
            className={`${INPUT} font-mono`}
            value={roleArn}
            onChange={(e) => setRoleArn(e.target.value)}
            placeholder="arn:aws:iam::123456789012:role/AtlasReadOnly"
          />
        </Field>
        <Field label="Regions" hint="comma-separated, empty → defaults">
          <input
            className={`${INPUT} font-mono`}
            value={regions}
            onChange={(e) => setRegions(e.target.value)}
            placeholder="us-east-1, eu-west-1"
          />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Client name" hint="optional">
            <input
              className={INPUT}
              value={clientName}
              onChange={(e) => setClientName(e.target.value)}
              placeholder="Acme Corp"
            />
          </Field>
          <Field label="AWS profile" hint="optional">
            <input
              className={`${INPUT} font-mono`}
              value={profile}
              onChange={(e) => setProfile(e.target.value)}
              placeholder="default"
            />
          </Field>
        </div>

        {error && (
          <p role="alert" className="rounded border border-danger/40 px-3 py-2 text-sm text-danger">
            {error}
          </p>
        )}

        <div className="mt-1 flex justify-end gap-2">
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" disabled={create.isPending}>
            {create.isPending ? 'Registering…' : 'Register account'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
