"""pet_records use cases (facade).

Implementation lives under use_cases_impl/.
"""

from app.modules.pet_records.app.use_cases_impl.correct_record import CorrectRecord
from app.modules.pet_records.app.use_cases_impl.create_record import CreateRecord, CreateRecordResult
from app.modules.pet_records.app.use_cases_impl.delete_record import DeleteRecord
from app.modules.pet_records.app.use_cases_impl.get_record import GetRecord
from app.modules.pet_records.app.use_cases_impl.list_records import ListRecords

__all__ = [
    "CorrectRecord",
    "CreateRecord",
    "CreateRecordResult",
    "DeleteRecord",
    "GetRecord",
    "ListRecords",
]
