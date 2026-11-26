from sqlalchemy import (CheckConstraint, Column, DateTime, Float, ForeignKey, Index, Integer,
                        JSON, String, Table, text)
from core.db import metadata

counts = Table('count_frames',metadata,
    Column('code',String(22),primary_key=True),
    Column('placement_code',String(22),ForeignKey('table_case_placements.code'),nullable=False,unique=True),
    Column('table_count',Integer,nullable=False),
    Column('return_count',Integer,nullable=False),
    Column('covered_ratio',Float,nullable=False),
    Column('blur_share',Float,nullable=False),
    Column('edge_overlap',Float,nullable=False),
    Column('handoff_gap',Float,nullable=False),
    Column('model_segment',String(18),nullable=False),
    Column('votes',JSON,nullable=False),
    Column('missing',Integer,nullable=False),
    Column('compute_token',String(32),nullable=False,unique=True),
    Column('signed_by',String(80),nullable=False),
    CheckConstraint('table_count >= 0 AND return_count >= 0 AND missing >= 0'),
)

issues = Table(
    'custody_discrepancies',metadata,
    Column('code',String(26),primary_key=True),
    Column('case_code',String(22),ForeignKey('lidded_cases.code'),nullable=False),
    Column('placement_code',String(22),ForeignKey('table_case_placements.code'),nullable=False),
    Column('frame_code',String(22),ForeignKey('count_frames.code'),unique=True),
    Column('conflicting_table',String(22),ForeignKey('banquet_tables.code')),
    Column('category',String(16),nullable=False),
    Column('state',String(16),nullable=False,default='open'),
    Column('responsible_segment',String(18)),
    Column('responsible_name',String(48)),
    Column('released_count',Integer),
    Column('resolved_by',String(80)),
    CheckConstraint("category IN ('label_conflict','count_loss')"),
    CheckConstraint("state IN ('open','assigned','resolved')"),
    CheckConstraint("(frame_code IS NULL AND conflicting_table IS NOT NULL) OR "
                    "(frame_code IS NOT NULL AND conflicting_table IS NULL)"),
)

recounts = Table(
    'blind_recounts',metadata,
    Column('code',String(26),primary_key=True),
    Column('placement_code',String(22),ForeignKey('table_case_placements.code'),nullable=False,unique=True),
    Column('table_code',String(22),ForeignKey('banquet_tables.code'),nullable=False),
    Column('state',String(16),nullable=False,default='queued'),
    Column('source_by',String(80),nullable=False),
    Column('priority_gap',Float,nullable=False),
    Column('first_table_count',Integer,nullable=False),
    Column('first_return_count',Integer,nullable=False),
    Column('first_segment',String(18),nullable=False),
    Column('first_votes',JSON,nullable=False),
    Column('created_at',DateTime,nullable=False),
    Column('claimed_by',String(80)),
    Column('claimed_at',DateTime),
    Column('table_count',Integer),
    Column('return_count',Integer),
    Column('covered_ratio',Float),
    Column('blur_share',Float),
    Column('edge_overlap',Float),
    Column('handoff_gap',Float),
    Column('recorded_epoch',Integer),
    Column('recorded_at',DateTime),
    Column('signed_frame',String(22),ForeignKey('count_frames.code'),unique=True),
    CheckConstraint("state IN ('queued','claimed','recorded','signed')"),
    CheckConstraint("(state='queued' AND claimed_by IS NULL) OR "
                    "(state<>'queued' AND claimed_by IS NOT NULL)"),
    CheckConstraint("state IN ('queued','claimed') OR "
                    "(table_count IS NOT NULL AND return_count IS NOT NULL AND covered_ratio IS NOT NULL "
                    "AND blur_share IS NOT NULL AND edge_overlap IS NOT NULL AND handoff_gap IS NOT NULL)"),
    CheckConstraint("table_count IS NULL OR table_count >= 0"),
    CheckConstraint("return_count IS NULL OR return_count >= 0"),
    # 一张复点单出窗期间全局只允许一张，新来的箱要等它交回读数
    Index('ux_blind_recounts_one_claimed','state',unique=True,
          postgresql_where=text("state='claimed'"),sqlite_where=text("state='claimed'")),
)
