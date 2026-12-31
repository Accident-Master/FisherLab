export const direction=x=>x>6000?1:x<4000?-1:0
export const label=x=>['反对','中立','支持'][direction(x)+1]

