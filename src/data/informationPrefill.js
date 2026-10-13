const groups=[['material','材质','产品材质'],['brand','品牌'],['shape','外形','杯型'],['style','画面风格','风格'],['tone','文案语气','语气'],['output_preference','输出偏好'],['capacity','容量'],['dimensions','尺寸','产品尺寸'],['weight','重量'],['color','颜色','杯身颜色']];
export function informationPrefill(field,known={}) {
 const aliases=groups.find(group=>group.includes(field))||[field];
 for(const layer of [known,known.product,known.attributes]) {
  if(!layer||typeof layer!=='object')continue;
  for(const key of [field,...aliases.filter(key=>key!==field)]) {
   const value=layer[key];
   if((typeof value==='string'&&value.trim())||typeof value==='number') {
    const source=layer===known?known.field_sources?.[key]:null;
    return {value:String(value),source:source?.kind==='memory'?'历史任务资料':'当前任务资料'};
   }
  }
 }
 return {value:'',source:''};
}
