from . import admin_bp
from utils.db.vendors import getVendorList, delete_vendor_unpaid_orders

def getVendorId()-> list:
    return [vendor["vendor_id"] for vendor in getVendorList()]

def deleteAll(vendorIds: list):
    for id in vendorIds:
        delete_vendor_unpaid_orders(id)
        
if __name__ == "__main__":
    ids = getVendorId()
    deleteAll(ids)