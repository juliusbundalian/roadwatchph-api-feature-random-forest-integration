import logging
import os
import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "mock")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "mock")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "roadwatch-storage")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")

class S3Service:
    def __init__(self):
        self.s3_client = None
        self.bucket_name = S3_BUCKET_NAME
        self.use_local_fs = False
        
        self.local_storage_dir = "local_storage"
        os.makedirs(self.local_storage_dir, exist_ok=True)
        
        if ENVIRONMENT != "test" and S3_ENDPOINT_URL:
            try:
                self.s3_client = boto3.client(
                    "s3",
                    aws_access_key_id=AWS_ACCESS_KEY_ID,
                    aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
                    region_name=AWS_REGION,
                    endpoint_url=S3_ENDPOINT_URL
                )
                self._ensure_bucket_exists()
                logger.info("S3 mode: connected, bucket='%s' region='%s'", self.bucket_name, AWS_REGION)
            except Exception as e:
                logger.warning("S3 connection failed: %s. Falling back to local filesystem.", e)
                self.use_local_fs = True
        else:
            self.use_local_fs = True
            logger.info("S3 mode: local filesystem (ENVIRONMENT=%s, S3_ENDPOINT_URL=%s)", ENVIRONMENT, S3_ENDPOINT_URL)

    def _ensure_bucket_exists(self):
        try:
            self.s3_client.head_bucket(Bucket=self.bucket_name)
        except ClientError as e:
            error_code = e.response["Error"]["Code"]
            if error_code == "404":
                # For LocalStack, we can create the bucket
                try:
                    self.s3_client.create_bucket(Bucket=self.bucket_name)
                    logger.info("Bucket '%s' created successfully.", self.bucket_name)
                except Exception as create_err:
                    logger.warning("Could not create bucket: %s", create_err)
                    self.use_local_fs = True
            else:
                self.use_local_fs = True

    def upload_file(self, file_content: bytes, object_name: str, content_type: str = "application/octet-stream") -> str:
        """
        Upload file content to S3 (or local filesystem) and return a reference URL/path.
        """
        logger.debug("Uploading: %s (%d bytes, %s)", object_name, len(file_content), content_type)
        
        if self.use_local_fs or not self.s3_client:
            file_path = os.path.join(self.local_storage_dir, object_name)
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(file_content)
            result = f"/static/{object_name}"
            logger.debug("Local write OK: %s -> %s", object_name, result)
            return result
        
        try:
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=object_name,
                Body=file_content,
                ContentType=content_type
            )
            if S3_ENDPOINT_URL:
                result = f"{S3_ENDPOINT_URL}/{self.bucket_name}/{object_name}"
            else:
                result = f"https://{self.bucket_name}.s3.amazonaws.com/{object_name}"
            logger.debug("S3 upload OK: %s", result)
            return result
        except Exception as e:
            logger.error("Error uploading to S3: %s. Saving locally instead.", e)
            file_path = os.path.join(self.local_storage_dir, object_name)
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(file_content)
            result = f"/static/{object_name}"
            logger.debug("Fallback local write OK: %s", result)
            return result

    def delete_file(self, object_name: str) -> None:
        """Delete an internally generated object key for failed-ingestion compensation."""
        local_root = os.path.abspath(self.local_storage_dir)
        local_path = os.path.abspath(os.path.join(local_root, object_name))
        if os.path.commonpath((local_root, local_path)) != local_root:
            raise ValueError("object name escapes storage root")
        if os.path.exists(local_path):
            os.remove(local_path)
        if self.s3_client and not self.use_local_fs:
            self.s3_client.delete_object(Bucket=self.bucket_name, Key=object_name)

# Global instance
s3_service = S3Service()
