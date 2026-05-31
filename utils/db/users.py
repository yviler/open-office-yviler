from utils.db.auth import _conn
from app.models.office.users import OfficeUser

def getAllUser():
    users = OfficeUser.query.all()
    return users 

def getUserInfo(id:int):
    return OfficeUser.query.filter_by(user_id=id)