import { useDetections } from '@/hooks/useDetections'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Link } from 'react-router'
import { HugeiconsIcon } from '@hugeicons/react'
import { MapPinIcon, File01Icon, ServerStack01Icon } from '@hugeicons/core-free-icons'

export default function Dashboard() {
  const { data: detections, isLoading } = useDetections({ limit: 5 })

  const severityColors: Record<string, 'destructive' | 'default' | 'secondary'> = {
    severe: 'destructive',
    moderate: 'default',
    minor: 'secondary',
  }

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-3">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-sm font-medium">Total Detections</CardTitle>
            <HugeiconsIcon icon={MapPinIcon} className="size-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {isLoading ? '...' : detections?.length ?? 0}+
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-sm font-medium">Open Reports</CardTitle>
            <HugeiconsIcon icon={File01Icon} className="size-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">—</div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-sm font-medium">Devices</CardTitle>
            <HugeiconsIcon icon={ServerStack01Icon} className="size-4 text-muted-foreground" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">—</div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Recent Detections</CardTitle>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <p className="text-sm text-muted-foreground">Loading...</p>
          ) : !detections?.length ? (
            <p className="text-sm text-muted-foreground">No detections yet.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>Severity</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Detected At</TableHead>
                  <TableHead></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {detections.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell className="font-mono text-xs">{d.id.slice(0, 12)}…</TableCell>
                    <TableCell>
                      {d.info ? (
                        <Badge variant={severityColors[d.info.severity_class] ?? 'secondary'}>
                          {d.info.severity_class}
                        </Badge>
                      ) : (
                        <Badge variant="outline">Unknown</Badge>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline">{d.status}</Badge>
                    </TableCell>
                    <TableCell>{new Date(d.detected_at).toLocaleDateString()}</TableCell>
                    <TableCell>
                      <Link
                        to={`/detections/${d.id}`}
                        className="text-sm text-primary hover:underline"
                      >
                        View
                      </Link>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}


