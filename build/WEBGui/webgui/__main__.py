import uvicorn

if __name__ == "__main__":
    uvicorn.run("webgui.server:application", factory=True, host="127.0.0.1", port=8080)
