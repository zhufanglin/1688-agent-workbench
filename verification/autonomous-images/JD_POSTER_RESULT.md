# 京东月饼海报独立测试

用户原话：做一张京东电商海报图。

输入只有本次月饼素材、上述brief；image_type=main（方形主图）、style=auto、confirmed_facts=[]、max_iterations=2。未手工补充设计要求，未使用历史成品参考图。

后端自动完成商品分析、文案审校、图片生成、OCR行归属与视觉检查。终态completed，2/2文案通过自动检查。初稿即通过，因此没有触发修正，不能计为完成了一轮模型迭代。

调用：火山视觉规划21.83秒、文案审校23.23秒、寒鹤gpt-image-2.5生图29.25秒、火山视觉质检17.09秒。共4次API，其中1次生图、3次分析/检查，API耗时91.40秒，不含OCR和本地调度。实际费用未返回。

结果jd-mooncake-poster.png，1024×1024，通过后端下载并校验SHA256。完整请求jd-poster-request.json、结果jd-poster-result.json。自动审核通过不是人工验收或100%保真保证。
