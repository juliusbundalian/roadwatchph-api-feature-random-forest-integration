import { BrowserRouter, Routes, Route } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Layout } from '@/components/Layout'
import Dashboard from '@/pages/Dashboard'
import Detections from '@/pages/Detections'
import DetectionDetail from '@/pages/DetectionDetail'
import DetectionReport from '@/pages/DetectionReport'
import Materials from '@/pages/Materials'
import DeviceRegister from '@/pages/DeviceRegister'

const queryClient = new QueryClient()

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="detections" element={<Detections />} />
            <Route path="detections/:id" element={<DetectionDetail />} />
            <Route path="detections/:id/report" element={<DetectionReport />} />
            <Route path="materials" element={<Materials />} />
            <Route path="devices/register" element={<DeviceRegister />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
