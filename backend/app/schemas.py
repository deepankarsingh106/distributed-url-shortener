from pydantic import BaseModel, ConfigDict, HttpUrl


class URLCreateRequest(BaseModel):
    """Request body schema for creating a shortened URL."""

    original_url: HttpUrl

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "original_url": "https://www.example.com/very/long/url",
            }
        }
    )


class URLCreateResponse(BaseModel):
    """Response body schema returned after creating a shortened URL."""

    original_url: str
    short_code: str
    short_url: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "original_url": "https://www.example.com/very/long/url",
                "short_code": "aB12xY9",
                "short_url": "http://localhost:8000/aB12xY9",
            }
        }
    )
