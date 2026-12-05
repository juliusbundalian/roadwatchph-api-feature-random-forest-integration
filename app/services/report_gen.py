import io
from datetime import datetime
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

def generate_dpwh_report_pdf(pothole_data: dict) -> bytes:
    """
    Generate a DPWH formatted pothole repair report PDF.
    pothole_data structure:
    {
        "id": "uuid",
        "device_id": "device_1",
        "detected_at": datetime,
        "lat": 14.5995,
        "lng": 120.9842,
        "accuracy_m": 3.5,
        "model_version": "yolov8-seg-v1.0",
        "info": {
            "area_cm2": 450.5,
            "diameter_cm": 24.0,
            "depth_cm": 8.5,
            "severity_class": "moderate",
            "segmentation_confidence": 0.89
        },
        "prediction": {
            "repair_method": "hot_mix",
            "labor_cost": 2500.0,
            "materials_cost": 1500.0,
            "total_cost": 4000.0,
            "confidence": 0.92,
            "model_version": "rf-v1.0",
            "repair_materials": [
                {
                    "name": "Hot Mix Asphalt",
                    "quantity": 2.5,
                    "unit": "bag",
                    "unit_cost": 500.0,
                    "subtotal": 1250.0
                },
                {
                    "name": "Tack Coat Emulsion",
                    "quantity": 1.0,
                    "unit": "liter",
                    "unit_cost": 250.0,
                    "subtotal": 250.0
                }
            ]
        }
    }
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36
    )
    
    styles = getSampleStyleSheet()
    
    # Custom styles
    title_style = ParagraphStyle(
        name="TitleStyle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#1A365D"), # Deep Navy
        alignment=1 # Center
    )
    
    subtitle_style = ParagraphStyle(
        name="SubTitleStyle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#718096"), # Slate
        alignment=1 # Center
    )
    
    section_heading = ParagraphStyle(
        name="SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#2B6CB0"), # Blue
        spaceBefore=10,
        spaceAfter=5
    )
    
    body_style = ParagraphStyle(
        name="BodyStyle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#2D3748")
    )
    
    body_bold_style = ParagraphStyle(
        name="BodyBoldStyle",
        parent=body_style,
        fontName="Helvetica-Bold"
    )

    story = []
    
    # Header Section
    story.append(Paragraph("REPUBLIC OF THE PHILIPPINES", subtitle_style))
    story.append(Paragraph("DEPARTMENT OF PUBLIC WORKS AND HIGHWAYS", title_style))
    story.append(Paragraph("AUTOMATED ROAD MAINTENANCE & DAMAGE ASSESSMENT REPORT", subtitle_style))
    story.append(Spacer(1, 15))
    
    # Report Meta Information Table
    meta_data = [
        [
            Paragraph("<b>Report ID:</b>", body_style), Paragraph(f"RW-{pothole_data['id'][:8].upper()}", body_style),
            Paragraph("<b>Date Generated:</b>", body_style), Paragraph(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), body_style)
        ],
        [
            Paragraph("<b>Source Device:</b>", body_style), Paragraph(pothole_data['device_id'], body_style),
            Paragraph("<b>Detection Time:</b>", body_style), Paragraph(str(pothole_data['detected_at']), body_style)
        ]
    ]
    meta_table = Table(meta_data, colWidths=[100, 160, 100, 180])
    meta_table.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#E2E8F0")),
        ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#F7FAFC")),
        ('BACKGROUND', (2,0), (2,-1), colors.HexColor("#F7FAFC")),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('TOPPADDING', (0,0), (-1,-1), 4),
    ]))
    story.append(meta_table)
    story.append(Spacer(1, 15))
    
    # Location & Edge AI Detection Details
    story.append(Paragraph("1. Edge AI Detection details", section_heading))
    
    lat = pothole_data.get('lat', 0.0)
    lng = pothole_data.get('lng', 0.0)
    acc = pothole_data.get('accuracy_m', 0.0)
    model = pothole_data.get('model_version', 'N/A')
    
    info = pothole_data.get('info') or {}
    area = info.get('area_cm2', 0.0)
    dia = info.get('diameter_cm', 0.0)
    depth = info.get('depth_cm', 0.0)
    severity = info.get('severity_class', 'N/A').upper()
    conf = info.get('segmentation_confidence', 0.0)
    
    detection_data = [
        [
            Paragraph("<b>Latitude:</b>", body_style), Paragraph(f"{lat:.6f}", body_style),
            Paragraph("<b>Pothole Area:</b>", body_style), Paragraph(f"{area:.1f} cm²", body_style)
        ],
        [
            Paragraph("<b>Longitude:</b>", body_style), Paragraph(f"{lng:.6f}", body_style),
            Paragraph("<b>Estimated Diameter:</b>", body_style), Paragraph(f"{dia:.1f} cm", body_style)
        ],
        [
            Paragraph("<b>GPS Accuracy:</b>", body_style), Paragraph(f"± {acc:.1f} m", body_style),
            Paragraph("<b>Max Depth:</b>", body_style), Paragraph(f"{depth:.1f} cm", body_style)
        ],
        [
            Paragraph("<b>YOLO Model Version:</b>", body_style), Paragraph(model, body_style),
            Paragraph("<b>Severity Class:</b>", body_bold_style), Paragraph(f"<b>{severity}</b>", body_bold_style)
        ],
        [
            Paragraph("<b>Segmentation Conf:</b>", body_style), Paragraph(f"{conf * 100:.1f}%", body_style),
            Paragraph("<b>Status:</b>", body_style), Paragraph(pothole_data.get('status', 'N/A').capitalize(), body_style)
        ]
    ]
    
    detection_table = Table(detection_data, colWidths=[120, 140, 120, 160])
    detection_table.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#E2E8F0")),
        ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#F7FAFC")),
        ('BACKGROUND', (2,0), (2,-1), colors.HexColor("#F7FAFC")),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('TOPPADDING', (0,0), (-1,-1), 4),
    ]))
    story.append(detection_table)
    story.append(Spacer(1, 15))
    
    # Repair Assessment & Cost Estimation
    story.append(Paragraph("2. Maintenance Assessment & Material Recommendation", section_heading))
    
    pred = pothole_data.get('prediction') or {}
    method = pred.get('repair_method', 'N/A').replace('_', ' ').title()
    labor = pred.get('labor_cost')
    mats_cost = pred.get('materials_cost')
    total = pred.get('total_cost')
    pred_conf = pred.get('confidence', 0.0)
    pred_model = pred.get('model_version', 'N/A')
    
    assessment_data = [
        [Paragraph("<b>Recommended Repair Method:</b>", body_bold_style), Paragraph(f"<b>{method}</b>", body_bold_style)],
        [Paragraph("<b>Model Prediction Confidence:</b>", body_style), Paragraph(f"{pred_conf * 100:.1f}% (Model: {pred_model})", body_style)],
    ]
    assessment_table = Table(assessment_data, colWidths=[180, 360])
    assessment_table.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#E2E8F0")),
        ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#F7FAFC")),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('TOPPADDING', (0,0), (-1,-1), 4),
    ]))
    story.append(assessment_table)
    story.append(Spacer(1, 10))
    
    # Materials table
    materials_headers = [
        Paragraph("<b>Material Item Name</b>", body_bold_style),
        Paragraph("<b>Unit</b>", body_bold_style),
        Paragraph("<b>Unit Cost</b>", body_bold_style),
        Paragraph("<b>Qty Required</b>", body_bold_style),
        Paragraph("<b>Subtotal (PHP)</b>", body_bold_style)
    ]
    
    materials_rows = [materials_headers]
    for mat in pred.get('repair_materials', []):
        materials_rows.append([
            Paragraph(mat.get('name', 'N/A'), body_style),
            Paragraph(mat.get('unit', 'N/A'), body_style),
            Paragraph("N/A" if mat.get('unit_cost') is None else f"₱{mat['unit_cost']:,.2f}", body_style),
            Paragraph(f"{mat.get('quantity', 0.0):.2f}", body_style),
            Paragraph("N/A" if mat.get('subtotal') is None else f"₱{mat['subtotal']:,.2f}", body_style)
        ])
        
    # Cost Summaries
    materials_rows.append([
        Paragraph("<b>Estimated Labor Cost:</b>", body_style), "", "", "",
        Paragraph("<b>N/A</b>" if labor is None else f"<b>₱{labor:,.2f}</b>", body_style)
    ])
    materials_rows.append([
        Paragraph("<b>Estimated Materials Cost:</b>", body_style), "", "", "",
        Paragraph("<b>N/A</b>" if mats_cost is None else f"<b>₱{mats_cost:,.2f}</b>", body_style)
    ])
    materials_rows.append([
        Paragraph("<b>Total Estimated Repair Cost:</b>", body_bold_style), "", "", "",
        Paragraph("<b>N/A</b>" if total is None else f"<b>₱{total:,.2f}</b>", body_bold_style)
    ])
    
    materials_table = Table(materials_rows, colWidths=[200, 60, 90, 80, 110])
    materials_table.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-3), 0.5, colors.HexColor("#CBD5E0")),
        ('GRID', (0,-3), (-1,-1), 0.5, colors.HexColor("#CBD5E0")),
        ('SPAN', (0,-3), (3,-3)),
        ('SPAN', (0,-2), (3,-2)),
        ('SPAN', (0,-1), (3,-1)),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#EDF2F7")),
        ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor("#EDF2F7")),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 5),
        ('TOPPADDING', (0,0), (-1,-1), 5),
        ('ALIGN', (4,0), (4,-1), 'RIGHT'),
    ]))
    story.append(materials_table)
    story.append(Spacer(1, 20))
    
    # Signature Section
    sig_data = [
        [Paragraph("Report Prepared By:", body_style), Paragraph("Verified and Approved By:", body_style)],
        [Spacer(1, 25), Spacer(1, 25)],
        [Paragraph("_____________________________<br/>RoadWatch Edge AI Ingestion Service", body_style),
         Paragraph("_____________________________<br/>DPWH District Maintenance Engineer", body_style)]
    ]
    sig_table = Table(sig_data, colWidths=[270, 270])
    sig_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'BOTTOM'),
        ('TOPPADDING', (0,0), (-1,-1), 0),
        ('BOTTOMPADDING', (0,0), (-1,-1), 0),
    ]))
    story.append(sig_table)
    
    doc.build(story)
    
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes
