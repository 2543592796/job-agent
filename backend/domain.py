from datetime import date, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

Degree = Literal['大专', '本科', '硕士', '博士']
Recruiting = Literal['校招', '实习', '社招']
Fact = Literal['degree', 'major', 'graduation_year', 'experience_years', 'confirmed_conditions']


class Profile(BaseModel):
    degree: Degree | None = None
    major: str = Field(default='', max_length=60)
    graduation_year: int | None = Field(default=None, ge=1990, le=2100)
    experience_years: float | None = Field(default=None, ge=0, le=70)
    confirmed_conditions: list[str] = Field(default_factory=list, max_length=100)


class Preferences(BaseModel):
    role: str = Field(default='', max_length=60)
    city: str = Field(default='', max_length=30)
    salary_min: int | None = Field(default=None, ge=0, le=1000000)
    recruiting: Recruiting | Literal[''] = ''
    employer_type: str = Field(default='', max_length=20)


class Requirement(BaseModel):
    field: Fact
    label: str = Field(min_length=1, max_length=150)
    allowed: list[str] = Field(default_factory=list, max_length=100)
    degree_min: Degree | None = None
    years_min: float | None = Field(default=None, ge=0, le=70)

    @model_validator(mode='after')
    def check_value(self):
        if self.field in {'major', 'graduation_year'} and not self.allowed:
            raise ValueError('专业和届别门槛必须设置允许值')
        if self.field == 'graduation_year' and any(not year.isascii() or not year.isdigit() for year in self.allowed):
            raise ValueError('允许的毕业年份必须是数字字符串')
        if self.field == 'degree' and not (self.degree_min or self.allowed):
            raise ValueError('学历门槛必须设置条件')
        if self.field == 'degree' and any(value not in {'大专', '本科', '硕士', '博士'} for value in self.allowed):
            raise ValueError('学历允许值无效')
        if self.field == 'experience_years' and self.years_min is None:
            raise ValueError('年限门槛必须设置下限')
        return self


class Job(BaseModel):
    id: str = Field(pattern=r'^[\w-]{1,64}$')
    title: str = Field(min_length=1, max_length=100)
    employer: str = Field(min_length=1, max_length=100)
    employer_type: str = Field(min_length=1, max_length=20)
    city: str = Field(min_length=1, max_length=30)
    salary: str = Field(default='', max_length=40)
    recruiting: Recruiting | Literal['类型待核实']
    category: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=2000)
    skills: list[str] = Field(max_length=40)
    requirements: list[Requirement] = Field(max_length=40)
    requirements_reviewed: bool
    status: Literal['open', 'closed', 'unknown']
    deadline: date | None = None
    verified_at: datetime | None = None
    source_page: str = ''
    application_url: str = ''

    @field_validator('source_page', 'application_url')
    @classmethod
    def validate_url(cls, url):
        if not url:
            return url
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('来源及报名地址必须是 HTTPS 公开链接')
        return url

    @field_validator('verified_at')
    @classmethod
    def time_has_zone(cls, value):
        if value is not None and value.utcoffset() is None:
            raise ValueError('最近核验时间必须有时区')
        return value


class Dataset(BaseModel):
    mode: Literal['demo', 'authorized']
    coverage: str
    collected_at: datetime
    authorization_reference: str = ''
    jobs: list[Job] = Field(max_length=5000)

    @model_validator(mode='after')
    def validate_source(self):
        if self.collected_at.utcoffset() is None:
            raise ValueError('获取时间必须有时区')
        if self.mode == 'authorized':
            if not self.authorization_reference.strip():
                raise ValueError('授权数据须保留授权凭证编号')
            for job in self.jobs:
                host = urlsplit(job.source_page).hostname
                if host not in {'www.zhidianmijin.com.cn', 'zhidianmijin.com.cn'}:
                    raise ValueError(f'{job.id} 缺少职点迷津来源链接')
        if len({job.id for job in self.jobs}) != len(self.jobs):
            raise ValueError('岗位数据包含重复编号')
        return self
