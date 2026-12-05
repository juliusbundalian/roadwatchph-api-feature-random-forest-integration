import { useParams, Link } from 'react-router'
import { useDetection } from '@/hooks/useDetections'
import { usePrediction, useRunPrediction } from '@/hooks/usePredictions'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { getReportPdfUrl } from '@/hooks/useReports'
import { PlaceholderImage } from '@/components/PlaceholderImage'

export default function DetectionDetail() {
  const { id } = useParams<{ id: string }>()
  const { data: detection, isLoading } = useDetection(id!)
  const { data: prediction } = usePrediction(id!)
  const runPrediction = useRunPrediction()

  if (isLoading) return <p className="text-muted-foreground">Loading...</p>
  if (!detection) return <p className="text-destructive">Detection not found.</p>

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-4">
        <Link to="/detections" className="text-sm text-muted-foreground hover:text-foreground">
          &larr; Back to Detections
        </Link>
      </div>

      <Card className="relative overflow-hidden">
        <PlaceholderImage
          src={detection.image_ref}
          severity={detection.info?.severity_class}
          alt="Pothole detection image"
          className="h-72 w-full"
        />
        <div className="absolute top-4 right-4">
          <Badge variant="outline" className="bg-background/80 backdrop-blur-sm font-mono text-xs">
            {detection.id.slice(0, 8)}…
          </Badge>
        </div>
      </Card>

      <div className="grid gap-6 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Detection Info</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div>
              <span className="text-muted-foreground">ID:</span>{' '}
              <span className="font-mono">{detection.id}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Device:</span>{' '}
              <span className="font-mono">{detection.device_id}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Detected:</span>{' '}
              {new Date(detection.detected_at).toLocaleString()}
            </div>
            <div>
              <span className="text-muted-foreground">Status:</span>{' '}
              <Badge variant="outline">{detection.status}</Badge>
            </div>
            <div>
              <span className="text-muted-foreground">Location:</span>{' '}
              {detection.lat.toFixed(6)}, {detection.lng.toFixed(6)}
            </div>
            <div>
              <span className="text-muted-foreground">Accuracy:</span> {detection.accuracy_m}m
            </div>
          </CardContent>
        </Card>

        {detection.info && (
          <Card>
            <CardHeader>
              <CardTitle>Pothole Details</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <div>
                <span className="text-muted-foreground">Severity:</span>{' '}
                <Badge
                  variant={
                    (
                      {
                        severe: 'destructive',
                        moderate: 'default',
                        minor: 'secondary',
                      } as const
                    )[detection.info.severity_class] ?? 'outline'
                  }
                >
                  {detection.info.severity_class}
                </Badge>
              </div>
              <div>
                <span className="text-muted-foreground">Area:</span>{' '}
                {detection.info.area_cm2.toFixed(1)} cm²
              </div>
              <div>
                <span className="text-muted-foreground">Diameter:</span>{' '}
                {detection.info.diameter_cm.toFixed(1)} cm
              </div>
              <div>
                <span className="text-muted-foreground">Depth:</span>{' '}
                {detection.info.depth_cm.toFixed(1)} cm
              </div>
              <div>
                <span className="text-muted-foreground">Confidence:</span>{' '}
                {(detection.info.segmentation_confidence * 100).toFixed(1)}%
              </div>
            </CardContent>
          </Card>
        )}
      </div>

      {prediction && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle>Repair Prediction</CardTitle>
            <Button
              variant="outline"
              size="sm"
              onClick={() => runPrediction.mutate(id!)}
              disabled={runPrediction.isPending}
            >
              {runPrediction.isPending ? 'Re-running...' : 'Re-run'}
            </Button>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div>
              <span className="text-muted-foreground">Method:</span>{' '}
              {prediction.repair_method}
            </div>
            <div>
              <span className="text-muted-foreground">Labor Cost:</span>{' '}
              {new Intl.NumberFormat('en-PH', {
                style: 'currency',
                currency: 'PHP',
              }).format(prediction.labor_cost)}
            </div>
            <div>
              <span className="text-muted-foreground">Materials Cost:</span>{' '}
              {new Intl.NumberFormat('en-PH', {
                style: 'currency',
                currency: 'PHP',
              }).format(prediction.materials_cost)}
            </div>
            <div>
              <span className="text-muted-foreground">Total Cost:</span>{' '}
              <span className="font-semibold">
                {new Intl.NumberFormat('en-PH', {
                  style: 'currency',
                  currency: 'PHP',
                }).format(prediction.total_cost)}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground">Confidence:</span>{' '}
              {(prediction.confidence * 100).toFixed(1)}%
            </div>
            <div>
              <span className="text-muted-foreground">Model:</span>{' '}
              {prediction.model_version}
            </div>
          </CardContent>
        </Card>
      )}

      <div className="flex gap-3">
        <Button asChild>
          <Link to={`/detections/${id}/report`}>View Report</Link>
        </Button>
        <Button variant="outline" asChild>
          <a href={getReportPdfUrl(id!)} target="_blank" rel="noreferrer">
            Download PDF
          </a>
        </Button>
      </div>
    </div>
  )
}
