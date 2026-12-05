import { Link } from 'react-router'
import { useDetections } from '@/hooks/useDetections'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PlaceholderImage } from '@/components/PlaceholderImage'

export default function Detections() {
  const { data: detections, isLoading } = useDetections({ limit: 50 })

  const severityColors: Record<string, 'destructive' | 'default' | 'secondary'> = {
    severe: 'destructive',
    moderate: 'default',
    minor: 'secondary',
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>All Detections</CardTitle>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <p className="text-sm text-muted-foreground">Loading...</p>
        ) : !detections?.length ? (
          <p className="text-sm text-muted-foreground">No detections found.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-16">Image</TableHead>
                <TableHead>ID</TableHead>
                <TableHead>Device</TableHead>
                <TableHead>Severity</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Location</TableHead>
                <TableHead>Detected At</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {detections.map((d) => (
                <TableRow key={d.id}>
                  <TableCell>
                    <PlaceholderImage
                      src={d.image_ref}
                      severity={d.info?.severity_class}
                      alt=""
                      className="size-12 rounded-md"
                    />
                  </TableCell>
                  <TableCell className="font-mono text-xs">{d.id.slice(0, 12)}…</TableCell>
                  <TableCell className="font-mono text-xs">{d.device_id.slice(0, 12)}…</TableCell>
                  <TableCell>
                    {d.info ? (
                      <Badge variant={severityColors[d.info.severity_class] ?? 'secondary'}>
                        {d.info.severity_class}
                      </Badge>
                    ) : (
                      <Badge variant="outline">—</Badge>
                    )}
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline">{d.status}</Badge>
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground">
                    {d.lat.toFixed(4)}, {d.lng.toFixed(4)}
                  </TableCell>
                  <TableCell className="text-xs">
                    {new Date(d.detected_at).toLocaleString()}
                  </TableCell>
                  <TableCell>
                    <Link
                      to={`/detections/${d.id}`}
                      className="text-sm text-primary hover:underline"
                    >
                      Details
                    </Link>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}
