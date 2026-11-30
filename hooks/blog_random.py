"""Provide the random blog link with all published post URLs."""


def on_env(env, *, config, files):
    blog = config.plugins.get("material/blog")
    posts = blog.blog.posts if blog and blog.config.enabled else []
    env.globals["blog_random_post_urls"] = [post.url for post in posts if not post.config.draft]
    return env
