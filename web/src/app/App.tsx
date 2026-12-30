import { createBrowserRouter, Navigate, RouterProvider } from 'react-router'

import { RootRedirect } from '../features/accounts/RootRedirect'
import { AdvisorPage } from '../features/advisor/AdvisorPage'
import { InventoryPage } from '../features/inventory/InventoryPage'
import { PricingPage } from '../features/pricing/PricingPage'
import { ServicesPage } from '../features/services/ServicesPage'
import { TimelinePage } from '../features/timeline/TimelinePage'
import { TopologyPage } from '../features/topology/TopologyPage'
import { Providers } from './providers'
import { Shell } from './Shell'

const router = createBrowserRouter([
  {
    element: <Shell />,
    children: [
      { path: '/', element: <RootRedirect /> },
      { path: '/a/:alias', element: <Navigate to="inventory" replace /> },
      { path: '/a/:alias/inventory', element: <InventoryPage /> },
      { path: '/a/:alias/topology', element: <TopologyPage /> },
      { path: '/a/:alias/advisor', element: <AdvisorPage /> },
      { path: '/a/:alias/pricing', element: <PricingPage /> },
      { path: '/a/:alias/services', element: <ServicesPage /> },
      { path: '/a/:alias/timeline', element: <TimelinePage /> },
      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
])

export function App() {
  return (
    <Providers>
      <RouterProvider router={router} />
    </Providers>
  )
}
