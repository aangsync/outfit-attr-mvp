from typing import Literal

from pydantic import BaseModel, Field, model_validator


Category = Literal[
    "top",
    "bottom",
    "dress",
    "outerwear",
    "shoes",
    "bag",
    "accessory",
    "jewelry",
    "hat",
    "other",
]


class BoundingBox(BaseModel):
    x: float = Field(ge=0, le=1, description="Left edge as a fraction of image width.")
    y: float = Field(ge=0, le=1, description="Top edge as a fraction of image height.")
    width: float = Field(gt=0, le=1, description="Width as a fraction of image width.")
    height: float = Field(gt=0, le=1, description="Height as a fraction of image height.")

    @model_validator(mode="after")
    def stay_inside_image(self) -> "BoundingBox":
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("bounding box must stay inside the image")
        return self


class ClothingItem(BaseModel):
    category: Category
    subcategory: str = Field(
        description="More specific type, e.g. 'wrap blouse', 'wide-leg jeans', 'platform boots'."
    )
    color_primary: str
    color_secondary: list[str] = Field(default_factory=list)
    pattern: str = Field(
        description="solid, stripe, floral, plaid, graphic, animal, abstract, lace, etc."
    )
    material_guess: str | None = Field(
        default=None,
        description="Best visual guess only, e.g. denim, leather, cotton, silk, knit, mesh.",
    )
    silhouette: str | None = None
    fit: str | None = Field(
        default=None,
        description="slim, regular, oversized, cropped, relaxed, bodycon, etc.",
    )
    length: str | None = None
    sleeve: str | None = None
    neckline: str | None = None
    rise: str | None = Field(default=None, description="For bottoms: low, mid, high.")
    heel_or_sole: str | None = Field(
        default=None, description="For shoes: flat, block heel, stiletto, platform, etc."
    )
    visible_details: list[str] = Field(
        default_factory=list,
        description="Buttons, zippers, embroidery, hardware, distressing, etc.",
    )
    style_tags: list[str] = Field(
        default_factory=list,
        description="Short style labels such as y2k, quiet luxury, streetwear, cottagecore.",
    )
    brand_guess: str | None = Field(
        default=None,
        description="Only if a logo or distinctive brand cue is clearly visible.",
    )
    search_query: str = Field(
        description="A short shopping search query that would find similar items."
    )
    bounding_box: BoundingBox | None = Field(
        default=None,
        description="Tight normalized x/y/width/height bounds around the visible item.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="How confident the model is that this item is present and described well.",
    )


class OutfitAnalysis(BaseModel):
    outfit_vibe: str
    palette: list[str]
    occasion_guess: list[str] = Field(default_factory=list)
    items: list[ClothingItem]
    notes: str | None = Field(
        default=None,
        description="Ambiguities: occlusion, lighting, layers that could not be confirmed.",
    )

