import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from ...database import get_db
from ...models import Report
from ...schemas import ReportResponse
from ...services.report_manager import get_or_generate_report

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/{detection_id}", response_model=None)
def get_report(
    detection_id: str,
    format: str = Query("json", enum=["json", "pdf"]),
    db: Session = Depends(get_db)
):
    """
    Get or generate a DPWH report for a pothole detection.
    If format is 'pdf', redirects to the stored PDF file.
    If format is 'json', returns the report details metadata.
    """
    logger.info("Report requested: detection_id='%s' format='%s'", detection_id, format)
    try:
        report = get_or_generate_report(db, detection_id)
        if format == "pdf":
            logger.info("PDF redirect: detection_id='%s' url='%s'", detection_id, report.pdf_url)
            return RedirectResponse(url=report.pdf_url)
        logger.info("Report returned: detection_id='%s' report_id='%s' status='%s'",
                    detection_id, report.id, report.status)
        return ReportResponse.from_orm(report)
    except ValueError as e:
        logger.warning("Report not found: detection_id='%s' error='%s'", detection_id, e)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )
    except Exception as e:
        logger.error("Report failed: detection_id='%s' error='%s'", detection_id, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch or generate report: {str(e)}"
        )

@router.delete("/{detection_id}", status_code=status.HTTP_200_OK)
def delete_report(detection_id: str, db: Session = Depends(get_db)):
    """Soft-delete the report for a detection."""
    report = db.query(Report).filter(
        Report.detected_pothole_id == detection_id,
        Report.deleted_at == None
    ).first()
    if not report:
        logger.warning("Report not found for delete: detection_id='%s'", detection_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    report.deleted_at = datetime.utcnow()
    db.commit()
    logger.info("Report soft-deleted: detection_id='%s'", detection_id)
    return {"deleted": True}
