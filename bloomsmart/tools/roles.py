from typing import Annotated

from fastapi import Depends

from models.user import UserModel
from tools.permissions import Permission, PermissionChecker, get_current_user


AuthenticatedUser = Annotated[
    UserModel,
    Depends(get_current_user),
]
ProductCatalogUser = Annotated[
    UserModel,
    Depends(PermissionChecker(Permission.PRODUCT_READ)),
]
ProductManager = Annotated[
    UserModel,
    Depends(PermissionChecker(Permission.PRODUCT_UPDATE)),
]
CustomerReader = Annotated[
    UserModel,
    Depends(PermissionChecker(Permission.CUSTOMER_READ)),
]
CustomerManager = Annotated[
    UserModel,
    Depends(PermissionChecker(Permission.CUSTOMER_UPDATE)),
]
WhatsAppUser = Annotated[
    UserModel,
    Depends(PermissionChecker(Permission.WHATSAPP_READ)),
]
