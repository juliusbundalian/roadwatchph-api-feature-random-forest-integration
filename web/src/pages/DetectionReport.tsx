import { useParams, Link } from 'react-router'
import { useReport } from '@/hooks/useReports'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { getReportPdfUrl } from '@/hooks/useReports'

export default function DetectionReport() {
  const { id } = useParams<{ id: string }>()
  const { data: report, isLoading, isError } = useReport(id!)

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-4">
        <Link
          to={`/detections/${id}`}
          className="text-sm text-muted-foreground hover:text-foreground"
        >
          &larr; Back to Detection
        </Link>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>DPWH Report</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          {isLoading ? (
            <p className="text-muted-foreground">Generating report...</p>
          ) : isError || !report ? (
            <p className="text-destructive">Failed to load report.</p>
          ) : (
            <>
              <div>
                <span className="text-muted-foreground">Report ID:</span>{' '}
                <span className="font-mono">{report.id}</span>
              </div>
              <div>
                <span className="text-muted-foreground">Status:</span>{' '}
                <Badge variant="outline">{report.status}</Badge>
              </div>
              <div>
                <span className="text-muted-foreground">Generated:</span>{' '}
                {new Date(report.generated_at).toLocaleString()}
              </div>
              <div className="pt-4">
                <Button asChild>
                  <a href={getReportPdfUrl(id!)} target="_blank" rel="noreferrer">
                    Download PDF
                  </a>
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
