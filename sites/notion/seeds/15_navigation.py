"""Internal paths for directory categories and the release notes' help references."""
def apply_seed(conn):
    targets={
        'Set up MCP controls →':'/zh-cn/help/mcp-connections-for-custom-agents',
        'Explore connections →':'/zh-cn/help/guides/use-ai-connectors-to-access-more-of-your-teams-knowledge',
        'Browse 150+ MCP connections →':'/zh-cn/help/notion-mcp',
        'Notion notifications in Microsoft Teams':'/inbox',
        '我需要什么技能？→':'/zh-cn/help/create-and-manage-skills',
        '连接到 GitHub →':'/zh-cn/help/guides/connect-custom-agents-to-mcp-integrations',
        '打开门户 →':'/developers/guides/notion-api/quick-start',
    }
    import re
    def destination(match):
        link=targets.get(re.sub('<[^>]+>','',match[2]).strip())
        if not link:return match[0]
        return re.sub('href="[^"]+"','href="'+link+'"',match[1])+match[2]+'</a>'
    for key,html in conn.execute("SELECT id,markup FROM web_parts WHERE markup LIKE '%<%'").fetchall():
        revised=re.sub('(<a [^>]+>)(.*?)</a>',destination,html,flags=re.S)
        revised=re.sub(r'(<a [^>]*href=")/zh-cn/explore-templates#school("[^>]*>)(市场|市集)',r'\1/zh-cn/explore-templates\2\3',revised)
        revised=revised.replace('>演示模式<span','>演示文稿模式<span')
        for category in ('work','personal','school'):
            revised=revised.replace('href="/zh-cn/explore-templates#'+category+'"','href="/zh-cn/templates/category/'+category+'"')
        revised=revised.replace('>演示模式</a>','>演示文稿模式</a>').replace('data-topic="演示模式"','data-topic="演示文稿模式"')
        revised=re.sub(r'(<a [^>]*href=")/zh-cn/explore-templates("[^>]*>)(市集)',r'\1/zh-cn/explore-templates#school\2\3',revised)
        if 'id="sales-form"' in revised:
            revised=revised.replace('工作电子邮件地址<span','工作电子邮件地址<span class="requiredText">（必填）</span><span')
        if html!=revised:conn.execute('UPDATE web_parts SET markup=? WHERE id=?',(revised,key))
