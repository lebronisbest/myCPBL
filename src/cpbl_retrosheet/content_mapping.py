"""
content_mapping.csv 로드 및 관리
"""

import csv
import re
from typing import Dict, Optional
from pathlib import Path

from .models import ContentMapping


def normalize_content(content: str) -> str:
    """content 문자열 정규화 (공백 제거)"""
    # 모든 공백 문자 제거
    return re.sub(r'\s+', '', content.strip())


def load_content_mapping(csv_path: str | Path) -> Dict[str, ContentMapping]:
    """
    content_mapping.csv 로드
    
    중복된 content가 있을 경우:
    - fs1이 유효한 수비수 번호(1-9)인 것을 우선
    - 그 외에는 먼저 나온 것 유지
    
    Args:
        csv_path: CSV 파일 경로
        
    Returns:
        content -> ContentMapping 딕셔너리
    """
    mapping: Dict[str, ContentMapping] = {}
    csv_path = Path(csv_path)
    
    if not csv_path.exists():
        return mapping
    
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            content = row.get('content', '').strip()
            if not content:
                continue
            
            # ContentMapping 생성
            new_mapping = ContentMapping(
                content=content,
                en=row.get('en', ''),
                event_group=row.get('event_group', ''),
                play_type=row.get('play_type', ''),
                sub_type=row.get('sub_type', ''),
                hit_location=row.get('hit_location', ''),
                fs1=row.get('fs1', ''),
                fs2=row.get('fs2', ''),
                fs3=row.get('fs3', ''),
                fs4=row.get('fs4', ''),
                batter_from=row.get('batter_from', ''),
                batter_to=row.get('batter_to', ''),
                batter_out=row.get('batter_out', 'false').lower() == 'true',
                runner_1b_from=row.get('runner_1b_from', ''),
                runner_1b_to=row.get('runner_1b_to', ''),
                runner_1b_out=row.get('runner_1b_out', 'false').lower() == 'true',
                runner_2b_from=row.get('runner_2b_from', ''),
                runner_2b_to=row.get('runner_2b_to', ''),
                runner_2b_out=row.get('runner_2b_out', 'false').lower() == 'true',
                runner_3b_from=row.get('runner_3b_from', ''),
                runner_3b_to=row.get('runner_3b_to', ''),
                runner_3b_out=row.get('runner_3b_out', 'false').lower() == 'true',
                err1_pos=row.get('err1_pos', ''),
                err2_pos=row.get('err2_pos', ''),
                err3_pos=row.get('err3_pos', ''),
                is_double_play=row.get('is_double_play', 'false').lower() == 'true',
                is_sacrifice=row.get('is_sacrifice', 'false').lower() == 'true',
            )
            
            # 정규화된 content를 키로 사용
            normalized = normalize_content(content)
            
            # 중복 content가 있으면 뒤에 나온 최신 행으로 덮어쓴다
            mapping[normalized] = new_mapping
    
    return mapping


def get_mapping(
    mapping_dict: Dict[str, ContentMapping],
    content: str
) -> Optional[ContentMapping]:
    """
    content에 해당하는 매핑 조회
    
    Args:
        mapping_dict: load_content_mapping()의 결과
        content: 조회할 content 문자열
        
    Returns:
        ContentMapping 또는 None
    """
    # 정규화된 content로 조회
    normalized = normalize_content(content)
    return mapping_dict.get(normalized)
