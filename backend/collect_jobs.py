"""Collect technical job cards from the public first page for an authorized review."""
import argparse
import os
import re
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import httpx
from lxml import html

from backend.domain import Dataset, Job, Requirement

ORIGIN = 'https://www.zhidianmijin.com.cn'
LIST_URL = ORIGIN + '/jobs'
USER_AGENT = 'CareerAgentReview/1.0'
TECH_ROLES = (
    ('后端开发', r'后端|服务端|后台开发'),
    ('前端开发', r'前端|网页开发'),
    ('全栈开发', r'全栈'),
    ('嵌入式软件', r'嵌入式'),
    ('算法研发', r'算法'),
    ('大模型研发', r'大模型|机器学习'),
    ('软件测试', r'软件测试|测试开发'),
    ('数据工程', r'数据工程|数据开发'),
    ('软件开发', r'软件开发|软件研发'),
    ('运维', r'运维'),
)
JOB_PATH = re.compile(r'/jobs/[0-9a-f-]{36}')


def parse_card(card):
    link = card.xpath('.//h3/a[@href]')
    if not link:
        return None
    title = link[0].text_content().strip()
    category = next((name for name, pattern in TECH_ROLES if re.search(pattern, title)), None)
    if not category:
        return None
    href = urlsplit(link[0].get('href'))
    if href.netloc or href.scheme or not JOB_PATH.fullmatch(href.path):
        raise ValueError('技术岗位链接格式发生变化')
    employer = card.xpath('string(.//*[contains(concat(" ",normalize-space(@class)," "), " job-result-employer ")]/*[@title][1]/@title)').strip()
    employer_type = card.xpath('string(.//*[contains(concat(" ",normalize-space(@class)," "), " job-result-employer ")]/*[@data-slot="badge" and not(@data-source-class)][1])').strip()
    city = card.xpath('string(.//*[contains(@class,"lucide-map-pin")]/following-sibling::span[1])').strip()
    if not employer or not city:
        raise ValueError(f'{title} 的单位或地点字段缺失')
    tags = [x.text_content().strip() for x in card.xpath('.//ul[@aria-label="岗位要求"]/li')]
    recruiting = next((s for s in tags if s in {'校招', '社招', '实习'}), '类型待核实')
    requirements = []
    for tag in tags:
        degree = re.fullmatch(r'(大专|本科|硕士|博士)(及以上)?', tag)
        if degree:
            if degree[2]:
                requirements.append(Requirement(field='degree', label=tag, degree_min=degree[1]))
            else:
                requirements.append(Requirement(field='degree', label=tag, allowed=[degree[1]]))
    deadline_text = card.xpath('string(.//*[@data-deadline])').strip()
    parts = re.search(r'(\d{4})年(\d{1,2})月(\d{1,2})日', deadline_text)
    deadline = date(*map(int, parts.groups())) if parts else None
    description = '公开列表所列要求：' + '；'.join(tags) if tags else '公开列表未列出具体要求。'
    if deadline_text == '无固定截止日期':
        description += '。列表标注无固定截止日期。'
    return Job(id=href.path.rsplit('/', 1)[1], title=title, employer=employer,
               employer_type=employer_type or '单位性质待核实', city=city, recruiting=recruiting,
               category=category, description=description, skills=[], requirements=requirements,
               requirements_reviewed=False, status='unknown', deadline=deadline, source_page=ORIGIN + href.path)


def public_page():
    with httpx.Client(headers={'User-Agent': USER_AGENT}, timeout=10, follow_redirects=False) as client:
        rules_response = client.get(ORIGIN + '/robots.txt')
        rules_response.raise_for_status()
        rules = RobotFileParser()
        rules.parse(rules_response.text.splitlines())
        if not rules.can_fetch(USER_AGENT, LIST_URL):
            raise ValueError('站点规则未允许读取公开岗位列表')
        page = client.get(LIST_URL)
        page.raise_for_status()
        return page.text


def collect(markup, authorization_reference, collected_at):
    cards = html.fromstring(markup).xpath('//main//article[@data-job-card]')
    if not cards:
        raise ValueError('未找到公开岗位卡片，请检查页面是否需要登录或结构已变更')
    jobs = [job for card in cards if (job := parse_card(card))]
    return Dataset(mode='authorized', collected_at=collected_at, authorization_reference=authorization_reference,
                   coverage=f'职点迷津公开岗位列表首页 {len(cards)} 张卡片，按岗位名称筛得 {len(jobs)} 个技术岗。仅用于本次考题评审，报名信息待原公告核验。',
                   jobs=jobs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--authorization-reference', required=True)
    args = parser.parse_args()
    snapshot = collect(public_page(), args.authorization_reference, datetime.now(ZoneInfo('Asia/Shanghai')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False) as temp:
        temp.write(snapshot.model_dump_json(indent=2) + '\n')
    try:
        os.replace(temp.name, args.output)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    print(snapshot.coverage)


if __name__ == '__main__':
    main()
