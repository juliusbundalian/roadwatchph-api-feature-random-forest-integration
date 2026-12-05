import logging
import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from ...database import get_db
from ...models import Material, RepairMaterial
from ...schemas import MaterialResponse, MaterialCreate, MaterialUpdate

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("", response_model=List[MaterialResponse])
def list_materials(db: Session = Depends(get_db)):
    """
    List all repair materials and their unit costs from the DPWH schedule.
    """
    materials = db.query(Material).all()
    logger.info("Listed %d materials", len(materials))
    return materials

@router.post("", response_model=MaterialResponse, status_code=status.HTTP_201_CREATED)
def create_material(material_in: MaterialCreate, db: Session = Depends(get_db)):
    """Add a new material to the catalog."""
    existing = db.query(Material).filter(Material.name == material_in.name).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Material '{material_in.name}' already exists")
    material = Material(
        id=str(uuid.uuid4()),
        name=material_in.name,
        unit_cost=material_in.unit_cost,
        unit=material_in.unit,
    )
    db.add(material)
    db.commit()
    db.refresh(material)
    logger.info("Material created: id='%s' name='%s'", material.id, material.name)
    return material

@router.patch("/{material_id}", response_model=MaterialResponse)
def update_material(material_id: str, material_in: MaterialUpdate, db: Session = Depends(get_db)):
    """Update a material's name, unit cost, or unit."""
    material = db.query(Material).filter(Material.id == material_id).first()
    if not material:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Material not found")
    if material_in.name is not None:
        existing = db.query(Material).filter(Material.name == material_in.name, Material.id != material_id).first()
        if existing:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Material '{material_in.name}' already exists")
        material.name = material_in.name
    if material_in.unit_cost is not None:
        material.unit_cost = material_in.unit_cost
    if material_in.unit is not None:
        material.unit = material_in.unit
    db.commit()
    db.refresh(material)
    logger.info("Material updated: id='%s'", material_id)
    return material

@router.delete("/{material_id}", status_code=status.HTTP_200_OK)
def delete_material(material_id: str, db: Session = Depends(get_db)):
    """Delete a material. Fails with 409 if referenced by any prediction."""
    material = db.query(Material).filter(Material.id == material_id).first()
    if not material:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Material not found")
    ref_count = db.query(RepairMaterial).filter(RepairMaterial.material_id == material_id).count()
    if ref_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete material '{material.name}': used in {ref_count} prediction(s)"
        )
    db.delete(material)
    db.commit()
    logger.info("Material deleted: id='%s' name='%s'", material_id, material.name)
    return {"deleted": True}
