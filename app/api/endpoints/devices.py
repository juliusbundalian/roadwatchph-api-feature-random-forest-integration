import logging
import uuid
from datetime import datetime
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from ...database import get_db
from ...models import Device
from ...schemas import DeviceCreate, DeviceRegisterSuccess, DeviceResponse, DeviceUpdate
from ...services.auth import generate_api_key, hash_api_key, require_operator
from ...services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("", response_model=List[DeviceResponse])
def list_devices(db: Session = Depends(get_db)):
    """List all registered devices."""
    devices = db.query(Device).filter(Device.deleted_at == None).all()
    logger.info("Listed %d device(s)", len(devices))
    return devices

@router.post("", response_model=DeviceRegisterSuccess, status_code=status.HTTP_201_CREATED)
def register_device(
    device_in: DeviceCreate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """
    Register a new Pi/dashcam device.
    Generates a unique device_id and an API key.
    The plain API key is returned ONLY once in this response.
    """
    raw_api_key = generate_api_key()
    hashed_key = hash_api_key(raw_api_key)
    
    device_id = f"dev_{uuid.uuid4().hex[:10]}"
    logger.info("Registering device: label='%s' device_id='%s'", device_in.label, device_id)
    
    new_device = Device(
        device_id=device_id,
        label=device_in.label,
        api_key_hash=hashed_key,
        registered_at=datetime.utcnow()
    )
    
    try:
        db.add(new_device)
        record_audit(
            db, resource_type="device", resource_id=device_id, actor=operator,
            action="device_create", field="label", new_value=device_in.label,
        )
        db.commit()
        db.refresh(new_device)
    except Exception:
        db.rollback()
        logger.error("Device registration failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Device registration failed",
        )
    
    logger.info("Device registered: device_id='%s' label='%s'", device_id, device_in.label)
    return DeviceRegisterSuccess(
        device_id=new_device.device_id,
        label=new_device.label,
        api_key=raw_api_key,
        registered_at=new_device.registered_at
    )

@router.delete("/{device_id}", status_code=status.HTTP_200_OK)
def delete_device(
    device_id: str,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Soft-delete a device. Its detection history is preserved."""
    device = db.query(Device).filter(Device.device_id == device_id, Device.deleted_at == None).first()
    if not device:
        logger.warning("Device not found for delete: device_id='%s'", device_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    device.deleted_at = datetime.utcnow()
    record_audit(
        db, resource_type="device", resource_id=device_id, actor=operator,
        action="device_delete", field="deleted_at", new_value=device.deleted_at,
    )
    db.commit()
    logger.info("Device soft-deleted: device_id='%s'", device_id)
    return {"deleted": True}

@router.patch("/{device_id}", response_model=DeviceResponse)
def update_device(
    device_id: str,
    device_in: DeviceUpdate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Update a device's label."""
    device = db.query(Device).filter(Device.device_id == device_id, Device.deleted_at == None).first()
    if not device:
        logger.warning("Device not found for update: device_id='%s'", device_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    if device_in.label is not None:
        previous = device.label
        device.label = device_in.label
        if previous != device.label:
            record_audit(
                db, resource_type="device", resource_id=device_id, actor=operator,
                action="device_update", field="label",
                previous_value=previous, new_value=device.label,
            )
    db.commit()
    db.refresh(device)
    logger.info("Device updated: device_id='%s' label='%s'", device_id, device.label)
    return device
