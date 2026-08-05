"""验证 Tavily 配置和真实搜索链路，不输出 API Key 或完整网页正文。"""

from urllib.parse import urlparse

from app.tools.tavily_tool import get_tavily_client


def main() -> None:
    response = get_tavily_client().search(
        query="International Federation of Robotics World Robotics 2025 China installations",
        topic="general",
        max_results=3,
        include_raw_content=False,
    )
    results = response.get("results", [])
    if not results:
        raise RuntimeError("Tavily 请求成功但没有返回搜索结果。")

    valid_urls = []
    for item in results:
        url = item.get("url", "")
        parsed = urlparse(url)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            valid_urls.append(url)

    if not valid_urls:
        raise RuntimeError("Tavily 返回结果中没有有效的 HTTP(S) 来源链接。")

    print("tavily_search=OK")
    print(f"result_count={len(results)}")
    print(f"valid_url_count={len(valid_urls)}")
    for url in valid_urls:
        print(f"source={url}")


if __name__ == "__main__":
    main()
