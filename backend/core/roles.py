from enum import StrEnum

class Role(StrEnum):
    OPERATOR = 'operator'
    OPERATOR_SECOND = 'operator2'
    REVIEWER = 'reviewer'
    VIEWER = 'viewer'

WRITE = (Role.OPERATOR, Role.OPERATOR_SECOND, Role.REVIEWER)
REVIEW = (Role.REVIEWER,)
READ = tuple(Role)
