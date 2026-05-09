import alibabacloud_oss_v2 as oss
from fastapi import APIRouter, UploadFile, File, HTTPException
from datetime import timedelta
import os
import httpx
from httpx import TimeoutException, RequestError
from common.logger import logger
# 加载环境变量
from dotenv import load_dotenv

load_dotenv()
router = APIRouter()

# 从环境变量中加载凭证信息，用于身份验证
credentials_provider = oss.credentials.EnvironmentVariableCredentialsProvider()

# 加载SDK的默认配置，并设置凭证提供者
cfg = oss.config.load_default()
cfg.credentials_provider = credentials_provider

# 方式一：只填写Region（推荐）
# 必须指定Region ID，SDK会根据Region自动构造HTTPS访问域名
cfg.region = 'cn-beijing'

# 使用配置好的信息创建OSS客户端
client = oss.Client(cfg)

# OSS 域名配置
OSS_ENDPOINT = os.getenv("OSS_ENDPOINT", "oss-cn-beijing.aliyuncs.com")
OSS_BUCKET = os.getenv("OSS_BUCKET")


@router.get("/oss/presign")
def chat_endpoint(filename: str):
    # 根据文件扩展名判断 Content-Type
    content_type_map = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "ipeg": "image/jpeg",
        "png": "image/png",
        "gif": "image/gif",
        "webp": "image/webp",
    }
    ext = filename.split(".")[-1].lower() if "." in filename else "jpg"
    content_type = content_type_map.get(ext, "application/octet-stream")

    pre_result = client.presign(oss.PutObjectRequest(
        bucket=OSS_BUCKET,
        key=filename,
        content_type=content_type,
    ), expires=timedelta(seconds=3600))

    # 返回上传 URL 和可访问的图片路径
    return {
        "uploadUrl": pre_result.url.strip('"'),
        "contentType": content_type,
        "accessUrl": f"https://{OSS_BUCKET}.{OSS_ENDPOINT}/{filename}"
    }


@router.post("/oss/upload")
async def upload_image(file: UploadFile = File(...)):
    """后端代传 OSS，避免浏览器跨域 PUT 失败。"""
    if not OSS_BUCKET:
        raise HTTPException(status_code=500, detail="OSS_BUCKET 未配置")

    original_name = file.filename or "image.jpg"
    ext = original_name.split(".")[-1].lower() if "." in original_name else "jpg"
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in original_name.rsplit(".", 1)[0])
    filename = f"uploads/{int(__import__('time').time() * 1000)}-{safe_name}.{ext}"

    content_type_map = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "ipeg": "image/jpeg",
        "png": "image/png",
        "gif": "image/gif",
        "webp": "image/webp",
    }
    content_type = content_type_map.get(ext, file.content_type or "application/octet-stream")

    pre_result = client.presign(oss.PutObjectRequest(
        bucket=OSS_BUCKET,
        key=filename,
        content_type=content_type,
    ), expires=timedelta(seconds=3600))

    upload_url = pre_result.url.strip('"')
    file_bytes = await file.read()

    try:
        # trust_env=False: 避免误走系统代理导致 OSS 上传超时
        async with httpx.AsyncClient(timeout=120, trust_env=False) as http:
            put_resp = await http.put(
                upload_url,
                content=file_bytes,
                headers={"Content-Type": content_type}
            )
    except TimeoutException as e:
        logger.error("上传 OSS 超时: filename=%s, err=%s", filename, str(e))
        raise HTTPException(
            status_code=504,
            detail={
                "message": "上传 OSS 超时",
                "filename": filename
            }
        )
    except RequestError as e:
        logger.error("上传 OSS 网络异常: filename=%s, err=%s", filename, str(e))
        raise HTTPException(
            status_code=502,
            detail={
                "message": "上传 OSS 网络异常",
                "filename": filename,
                "error": str(e)
            }
        )

    if put_resp.status_code >= 400:
        # 透传 OSS 返回体，便于定位签名/权限/地域等问题
        oss_error_text = (put_resp.text or "").strip()
        logger.error(
            "上传 OSS 失败: status=%s, filename=%s, response=%s",
            put_resp.status_code,
            filename,
            oss_error_text
        )
        raise HTTPException(
            status_code=502,
            detail={
                "message": "上传 OSS 失败",
                "status_code": put_resp.status_code,
                "filename": filename,
                "oss_response": oss_error_text[:1200]
            }
        )

    return {
        "accessUrl": f"https://{OSS_BUCKET}.{OSS_ENDPOINT}/{filename}",
        "filename": filename,
        "contentType": content_type
    }
