"""Explicit chat attachment role assignment; no visual role guesses."""
import re

ROLE_NAMES={'商品图':'product','模特图':'model','风格图':'style','风格参考图':'style','构图参考图':'style'}

def assign_roles(text,images,required=()):
    assigned={}
    pattern=r'(商品图|模特图|风格参考图|构图参考图|风格图)\s*[:：]\s*第?([0-9]+)张?'
    for match in re.finditer(pattern,text):
        role=ROLE_NAMES[match[1]];index=int(match[2])-1
        if index<0 or index>=len(images):raise ValueError('图片编号超出范围')
        assigned[role]=images[index].id
    if not assigned and len(images)==1:assigned={'product':images[0].id}
    if 'product' not in assigned:raise ValueError('请指定商品图')
    if len(set(assigned.values()))!=len(assigned):raise ValueError('同一图片不能充当多个角色')
    if len(images)>len(assigned):raise ValueError('存在未指定用途的图片')
    if any(role not in assigned for role in required):raise ValueError('此任务缺少风格参考图')
    return assigned
