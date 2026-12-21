import uvicorn


def main() -> None:
    uvicorn.run("cognify_ai.app.main:app", host="0.0.0.0", port=8000, reload=True, access_log=False)


if __name__ == "__main__":
    main()
