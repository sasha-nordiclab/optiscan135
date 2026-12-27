// Paths as the server writes them: with "/", on Windows with "\".
export const lastPart = (path) => path.split(/[\\/]/).filter(Boolean).pop() || path;  // the name of the file or folder
